"""Command-line interface: run, diff, history, export, validate-config, demo."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TextIO

from yolab_web_watch import __version__
from yolab_web_watch.config import ConfigError, LoadedConfig, config_warnings, load_config
from yolab_web_watch.diff import DiffResult, compare
from yolab_web_watch.export import to_csv, to_json
from yolab_web_watch.notify import change_lines
from yolab_web_watch.redact import RedactingFilter
from yolab_web_watch.runner import SourceOutcome, run
from yolab_web_watch.store import Snapshot, Store

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

DEFAULT_CONFIG = "yww.yaml"


def _local(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _table(rows: list[list[str]], out: TextIO) -> None:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for row in rows:
        out.write("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() + "\n")


def setup_logging(verbosity: int) -> None:
    level = {0: logging.WARNING, 1: logging.INFO}.get(verbosity, logging.DEBUG)
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    if verbosity < 2:
        # httpx logs every request at INFO; keep that for -vv.
        logging.getLogger("httpx").setLevel(logging.WARNING)


# -- run ----------------------------------------------------------------------------


def _counts(o: SourceOutcome) -> tuple[str, str, str]:
    if o.diff is None or o.status == "baseline":
        return "-", "-", "-"
    return str(len(o.diff.added)), str(len(o.diff.removed)), str(len(o.diff.changed))


def _note(o: SourceOutcome) -> str:
    if o.status == "skipped":
        return f"next due {_local(o.next_due)} (use --force to run now)"
    if o.status == "failed":
        return o.detail
    if o.status == "baseline":
        return "first snapshot saved; changes are reported from the next run"
    return f"{len(o.warnings)} warning(s)" if o.warnings else ""


def print_run(outcomes: list[SourceOutcome], loaded: LoadedConfig, send: bool, out: TextIO) -> None:
    out.write(
        f"yolab-web-watch {__version__} · config {loaded.path.name} · db {loaded.db_path}\n\n"
    )
    rows = [["SOURCE", "STATUS", "PAGES", "RECORDS", "+ADD", "-DEL", "~CHG", "NOTE"]]
    for o in outcomes:
        pages = "-" if o.status in ("skipped", "failed") else str(o.pages)
        if o.cached_pages:
            pages += f" ({o.cached_pages} cached)"
        records = "-" if o.status in ("skipped", "failed") else str(o.records)
        rows.append([o.name, o.status, pages, records, *_counts(o), _note(o)])
    _table(rows, out)

    for o in outcomes:
        if o.warnings:
            out.write(f"\nwarnings for {o.name}:\n")
            for w in o.warnings:
                out.write(f"  ! {w}\n")
    for o in outcomes:
        if not o.message:
            continue
        if send:
            sent = ", ".join(
                f"{d.channel}: {d.status}" + (f" ({d.detail})" if d.detail else "")
                for d in o.deliveries
            )
            out.write(f"\nnotification for {o.name} → {sent}\n")
        else:
            out.write(f"\n--- notification preview: {o.name} (dry-run, not sent; add --send) ---\n")
            out.write(o.message + "\n")
            out.write("--- end of preview ---\n")


def _outcome_json(o: SourceOutcome) -> dict[str, object]:
    return {
        "source": o.name,
        "status": o.status,
        "detail": o.detail,
        "pages": o.pages,
        "cached_pages": o.cached_pages,
        "records": o.records,
        "snapshot_id": o.snapshot_id,
        "diff": o.diff.to_dict() if o.diff is not None else None,
        "warnings": o.warnings,
        "next_due": o.next_due.isoformat() if o.next_due else None,
        "notification": o.message,
        "deliveries": [
            {"channel": d.channel, "status": d.status, "detail": d.detail} for d in o.deliveries
        ],
    }


def cmd_run(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    with Store(loaded.db_path) as store:
        outcomes = run(loaded, store, only=args.source, force=args.force, send=args.send)
    if args.json:
        json.dump([_outcome_json(o) for o in outcomes], out, ensure_ascii=False, indent=2)
        out.write("\n")
    else:
        print_run(outcomes, loaded, args.send, out)
    failed = any(o.failed for o in outcomes) or any(
        d.status == "failed" for o in outcomes for d in o.deliveries
    )
    return EXIT_FAILED if failed else EXIT_OK


# -- diff -----------------------------------------------------------------------------


def _pick_pair(
    store: Store, source: str, from_id: int | None, to_id: int | None
) -> tuple[Snapshot, Snapshot]:
    def get(snapshot_id: int) -> Snapshot:
        snap = store.snapshot(snapshot_id)
        if snap is None or snap.source != source:
            raise ConfigError(f"snapshot #{snapshot_id} does not exist for source {source!r}")
        return snap

    history = store.snapshots(source)
    if to_id is not None:
        new = get(to_id)
    elif history:
        new = history[0]
    else:
        raise ConfigError(f"source {source!r} has no snapshots yet; run it first")
    if from_id is not None:
        return get(from_id), new
    older = [s for s in history if s.id < new.id]
    if not older:
        raise ConfigError(f"source {source!r} needs two snapshots to diff (only #{new.id} exists)")
    return older[0], new


def cmd_diff(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    source = loaded.config.source(args.source)
    with Store(loaded.db_path) as store:
        old, new = _pick_pair(store, source.name, args.from_id, args.to_id)
        shared = [f for f in new.fields if f in old.fields]
        diff = compare(
            store.records(old.id),
            store.records(new.id),
            compare_fields=shared,
            ignore_fields=source.ignore_fields,
        )
    if args.format == "json":
        payload = {"source": source.name, "from": old.id, "to": new.id, **diff.to_dict()}
        json.dump(payload, out, ensure_ascii=False, indent=2)
        out.write("\n")
        return EXIT_OK
    out.write(
        f"{source.name}: snapshot #{old.id} ({_local(old.created_at)}) → "
        f"#{new.id} ({_local(new.created_at)})\n"
    )
    _print_diff(diff, source_name=source.name, loaded=loaded, out=out)
    return EXIT_OK


def _print_diff(diff: DiffResult, *, source_name: str, loaded: LoadedConfig, out: TextIO) -> None:
    out.write(
        f"changed {len(diff.changed)}, added {len(diff.added)}, removed {len(diff.removed)}\n"
    )
    if not diff.total:
        out.write("no differences\n")
        return
    out.write("\n")
    for line in change_lines(diff, loaded.config.source(source_name)):
        out.write(f"  {line}\n")


# -- history ----------------------------------------------------------------------------


def cmd_history(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    with Store(loaded.db_path) as store:
        if args.source is None:
            rows = [["SOURCE", "INTERVAL", "LAST RUN", "STATUS", "SNAPSHOTS", "LAST ERROR"]]
            for source in loaded.config.sources:
                state = store.source_state(source.name)
                rows.append(
                    [
                        source.name,
                        f"{source.interval}s",
                        _local(state.last_attempt_at if state else None),
                        (state.last_status or "-") if state else "never run",
                        str(len(store.snapshots(source.name))),
                        (state.last_error or "") if state else "",
                    ]
                )
            _table(rows, out)
            return EXIT_OK
        source = loaded.config.source(args.source)
        snaps = store.snapshots(source.name, limit=args.limit)
    if not snaps:
        out.write(f"{source.name}: no snapshots yet\n")
        return EXIT_OK
    out.write(f"{source.name}: newest {len(snaps)} snapshot(s)\n\n")
    rows = [["ID", "TIME", "RECORDS", "PAGES", "+ADD", "-DEL", "~CHG", "WARNINGS"]]
    for s in snaps:
        if s.added is None:
            counts = ["baseline", "", ""]
        else:
            counts = [str(s.added), str(s.removed), str(s.changed)]
        rows.append(
            [
                f"#{s.id}",
                _local(s.created_at),
                str(s.record_count),
                str(s.pages),
                *counts,
                str(len(s.warnings)),
            ]
        )
    _table(rows, out)
    return EXIT_OK


# -- export -------------------------------------------------------------------------------


def cmd_export(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    source = loaded.config.source(args.source)
    with Store(loaded.db_path) as store:
        snap = store.snapshot(args.snapshot) if args.snapshot else store.latest(source.name)
        if snap is None or snap.source != source.name:
            raise ConfigError(f"no snapshot to export for source {source.name!r}")
        records = list(store.records(snap.id).values())
    text = (to_csv if args.format == "csv" else to_json)(records, snap.fields)
    if args.output:
        path = Path(args.output)
        # utf-8-sig so Excel on Windows opens Chinese CSV correctly.
        encoding = "utf-8-sig" if args.format == "csv" else "utf-8"
        path.write_text(text, encoding=encoding, newline="")
        sys.stderr.write(f"wrote {len(records)} record(s) from snapshot #{snap.id} to {path}\n")
    else:
        out.write(text)
    return EXIT_OK


# -- validate-config ----------------------------------------------------------------------


def cmd_validate(args: argparse.Namespace, loaded: LoadedConfig, out: TextIO) -> int:
    cfg = loaded.config
    out.write(f"OK: {loaded.path} ({len(cfg.sources)} source(s))\n")
    out.write(f"User-Agent: {cfg.user_agent.header()}\n")
    out.write(f"database:   {loaded.db_path}\n\n")
    rows = [["SOURCE", "HOST", "INTERVAL", "PAGES", "KEY", "FIELDS", "ROBOTS"]]
    from urllib.parse import urlsplit

    for s in cfg.sources:
        rows.append(
            [
                s.name,
                urlsplit(s.url).netloc,
                f"{s.interval}s",
                str(cfg.max_pages(s)),
                "+".join(s.key),
                str(len(s.fields)),
                "respect" if cfg.respects_robots(s) else "IGNORED",
            ]
        )
    _table(rows, out)
    notify = cfg.notify
    channels = [
        n for n, on in (("discord", notify.discord.enabled), ("line", notify.line.enabled)) if on
    ]
    out.write(
        "\nnotifications: "
        + (", ".join(channels) if channels else "none enabled")
        + " (sent only with `run --send`)\n"
    )
    for warning in config_warnings(loaded):
        out.write(f"warning: {warning}\n")
    return EXIT_OK


# -- entry point ----------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yolab-web-watch",
        description="Polite web data extraction, change detection and notifications.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-c", "--config", default=DEFAULT_CONFIG, help=f"YAML config (default: {DEFAULT_CONFIG})"
    )
    parser.add_argument("-v", "--verbose", action="count", default=0, help="-v info, -vv debug")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("run", help="fetch due sources, store snapshots, report changes")
    p.add_argument("--source", action="append", help="only this source (repeatable)")
    p.add_argument("--force", action="store_true", help="ignore each source's interval")
    p.add_argument("--send", action="store_true", help="really send notifications")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("diff", help="compare two snapshots (default: the latest two)")
    p.add_argument("--source", required=True)
    p.add_argument("--from", dest="from_id", type=int, help="older snapshot id")
    p.add_argument("--to", dest="to_id", type=int, help="newer snapshot id")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("history", help="list snapshots, or every source's status")
    p.add_argument("--source")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("export", help="export a snapshot as CSV or JSON")
    p.add_argument("--source", required=True)
    p.add_argument("--snapshot", type=int, help="snapshot id (default: latest)")
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("-o", "--output", help="write to a file instead of stdout")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("validate-config", help="check the config without fetching anything")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("demo", help="offline end-to-end demo against a bundled local site")
    p.add_argument("--workdir", default="demo-output", help="where to write the demo config/db")
    p.set_defaults(func=None)
    return parser


def _stdout() -> TextIO:
    stream: TextIO = sys.stdout
    reconfigure: Callable[..., None] | None = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        # A redirected stdout on Windows may be cp1252/cp950; never crash on a
        # character it cannot encode.
        reconfigure(errors="replace")
    return stream


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    if out is None:
        out = _stdout()
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    if args.command == "demo":
        from yolab_web_watch.demo import run_demo

        try:
            return run_demo(Path(args.workdir), out=out)
        except ConfigError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return EXIT_USAGE
    try:
        loaded = load_config(args.config)
        return int(args.func(args, loaded, out))
    except ConfigError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_USAGE
