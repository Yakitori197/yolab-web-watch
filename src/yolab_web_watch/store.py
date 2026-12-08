"""SQLite storage for snapshots, per-source state and the HTTP cache."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from yolab_web_watch.fetch.http import CacheEntry
from yolab_web_watch.parse import Record

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY,
    last_attempt_at TEXT,
    last_success_at TEXT,
    last_status TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    fields TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    pages INTEGER NOT NULL,
    added INTEGER,
    removed INTEGER,
    changed INTEGER,
    warnings TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_source ON snapshots(source, id);
CREATE TABLE IF NOT EXISTS records (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, key)
);
CREATE TABLE IF NOT EXISTS http_cache (
    url TEXT PRIMARY KEY,
    etag TEXT,
    last_modified TEXT,
    content_type TEXT,
    body BLOB NOT NULL,
    stored_at TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@dataclass(frozen=True)
class Snapshot:
    id: int
    source: str
    created_at: datetime
    fields: list[str]
    record_count: int
    pages: int
    added: int | None
    removed: int | None
    changed: int | None
    warnings: list[str]


@dataclass(frozen=True)
class SourceState:
    name: str
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_status: str | None
    last_error: str | None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            # WAL + NORMAL: far fewer fsyncs per run, still crash-safe.
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- snapshots ------------------------------------------------------------

    def save_snapshot(
        self,
        source: str,
        records: dict[str, Record],
        *,
        fields: list[str],
        pages: int,
        counts: tuple[int, int, int] | None,
        warnings: list[str],
        created_at: datetime | None = None,
    ) -> int:
        created = (created_at or utcnow()).isoformat()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO snapshots (source, created_at, fields, record_count, pages,"
                " added, removed, changed, warnings) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    source,
                    created,
                    json.dumps(fields),
                    len(records),
                    pages,
                    *(counts or (None, None, None)),
                    json.dumps(warnings, ensure_ascii=False),
                ),
            )
            snapshot_id = cur.lastrowid
            if snapshot_id is None:  # pragma: no cover - sqlite always sets it
                raise RuntimeError("snapshot insert returned no id")
            self.conn.executemany(
                "INSERT INTO records (snapshot_id, key, data) VALUES (?,?,?)",
                [
                    (snapshot_id, key, json.dumps(rec, ensure_ascii=False, sort_keys=True))
                    for key, rec in records.items()
                ],
            )
        return snapshot_id

    def _snapshot(self, row: sqlite3.Row) -> Snapshot:
        return Snapshot(
            id=row["id"],
            source=row["source"],
            created_at=datetime.fromisoformat(row["created_at"]),
            fields=json.loads(row["fields"]),
            record_count=row["record_count"],
            pages=row["pages"],
            added=row["added"],
            removed=row["removed"],
            changed=row["changed"],
            warnings=json.loads(row["warnings"]),
        )

    def snapshots(self, source: str, limit: int | None = None) -> list[Snapshot]:
        """Newest first."""
        sql = "SELECT * FROM snapshots WHERE source = ? ORDER BY id DESC"
        params: tuple[object, ...] = (source,)
        if limit is not None:
            sql += " LIMIT ?"
            params = (source, limit)
        return [self._snapshot(r) for r in self.conn.execute(sql, params)]

    def snapshot(self, snapshot_id: int) -> Snapshot | None:
        row = self.conn.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        return self._snapshot(row) if row else None

    def latest(self, source: str) -> Snapshot | None:
        found = self.snapshots(source, limit=1)
        return found[0] if found else None

    def records(self, snapshot_id: int) -> dict[str, Record]:
        rows = self.conn.execute(
            "SELECT key, data FROM records WHERE snapshot_id = ? ORDER BY key", (snapshot_id,)
        )
        return {r["key"]: json.loads(r["data"]) for r in rows}

    def prune(self, source: str, keep: int) -> int:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM snapshots WHERE source = ? AND id NOT IN "
                "(SELECT id FROM snapshots WHERE source = ? ORDER BY id DESC LIMIT ?)",
                (source, source, keep),
            )
        return cur.rowcount

    # -- source state ----------------------------------------------------------

    def source_state(self, name: str) -> SourceState | None:
        row = self.conn.execute("SELECT * FROM sources WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return SourceState(
            name=row["name"],
            last_attempt_at=_dt(row["last_attempt_at"]),
            last_success_at=_dt(row["last_success_at"]),
            last_status=row["last_status"],
            last_error=row["last_error"],
        )

    def record_attempt(
        self, name: str, *, ok: bool, status: str, error: str | None, at: datetime | None = None
    ) -> None:
        when = (at or utcnow()).isoformat()
        with self.conn:
            self.conn.execute(
                "INSERT INTO sources (name, last_attempt_at, last_success_at, last_status,"
                " last_error) VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET"
                " last_attempt_at = excluded.last_attempt_at,"
                " last_success_at = COALESCE(excluded.last_success_at, sources.last_success_at),"
                " last_status = excluded.last_status, last_error = excluded.last_error",
                (name, when, when if ok else None, status, error),
            )

    # -- HTTP cache (implements fetch.HttpCache) -------------------------------

    def get(self, url: str) -> CacheEntry | None:
        row = self.conn.execute("SELECT * FROM http_cache WHERE url = ?", (url,)).fetchone()
        if row is None:
            return None
        return CacheEntry(row["etag"], row["last_modified"], row["content_type"], row["body"])

    def put(self, url: str, entry: CacheEntry) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO http_cache"
                " (url, etag, last_modified, content_type, body, stored_at) VALUES (?,?,?,?,?,?)",
                (
                    url,
                    entry.etag,
                    entry.last_modified,
                    entry.content_type,
                    entry.body,
                    utcnow().isoformat(),
                ),
            )
