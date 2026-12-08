from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path

from yolab_web_watch.diff import compare
from yolab_web_watch.export import to_csv, to_json
from yolab_web_watch.fetch.http import CacheEntry
from yolab_web_watch.parse import record_key
from yolab_web_watch.store import Store


def keyed(*records: dict[str, object]) -> dict[str, dict[str, object]]:
    return {record_key(r, ["sku"]): r for r in records}  # type: ignore[arg-type]


def test_added_removed_changed() -> None:
    old = keyed({"sku": "A", "price": "10"}, {"sku": "B", "price": "20"})
    new = keyed({"sku": "A", "price": "9"}, {"sku": "C", "price": "30"})
    diff = compare(old, new, compare_fields=["sku", "price"])  # type: ignore[arg-type]
    assert [c.label for c in diff.added] == ["C"]
    assert [c.label for c in diff.removed] == ["B"]
    assert [(f.field, f.old, f.new) for f in diff.changed[0].fields] == [("price", "10", "9")]
    assert diff.total == 3 and len(diff.all()) == 3
    assert diff.to_dict()["counts"] == {"added": 1, "removed": 1, "changed": 1}


def test_edge_cases() -> None:
    same = keyed({"sku": "A", "price": "10", "seen": "now"})
    later = keyed({"sku": "A", "price": "10", "seen": "later"})
    # identical / ignored fields → no change
    assert compare(same, same, compare_fields=["sku", "price"]).total == 0  # type: ignore[arg-type]
    assert (
        compare(same, later, compare_fields=["sku", "price", "seen"], ignore_fields=["seen"]).total  # type: ignore[arg-type]
        == 0
    )
    # empty → everything added; everything → empty means everything removed
    assert len(compare({}, same, compare_fields=["sku"]).added) == 1  # type: ignore[arg-type]
    assert len(compare(same, {}, compare_fields=["sku"]).removed) == 1  # type: ignore[arg-type]
    # value ↔ None is a change; a field new to the config is not compared
    gone = keyed({"sku": "A", "price": None, "colour": "red"})
    diff = compare(same, gone, compare_fields=["sku", "price"])  # type: ignore[arg-type]
    assert [(f.old, f.new) for f in diff.changed[0].fields] == [("10", None)]
    # type change int ↔ str is reported
    assert (
        compare(
            keyed({"sku": "A", "n": 1}), keyed({"sku": "A", "n": "1"}), compare_fields=["n"]
        ).total
        == 1
    )  # type: ignore[arg-type]


def test_store_snapshots_state_cache_and_prune(tmp_path: Path) -> None:
    with Store(tmp_path / "sub" / "s.db") as store:
        assert store.latest("x") is None and store.source_state("x") is None
        t = datetime(2026, 12, 8, 1, 2, 3, tzinfo=UTC)
        ids = [
            store.save_snapshot(
                "x",
                keyed({"sku": str(i), "名稱": "茶"}),  # type: ignore[arg-type]
                fields=["sku", "名稱"],
                pages=1,
                counts=None if i == 0 else (1, 0, 0),
                warnings=["w"],
                created_at=t,
            )
            for i in range(4)
        ]
        latest = store.latest("x")
        assert latest is not None and latest.id == ids[-1] and latest.warnings == ["w"]
        assert store.records(ids[0]) == keyed({"sku": "0", "名稱": "茶"})
        assert store.prune("x", keep=2) == 2
        assert [s.id for s in store.snapshots("x")] == ids[:1:-1]
        assert store.snapshot(ids[0]) is None and store.records(ids[0]) == {}

        store.record_attempt("x", ok=True, status="baseline", error=None, at=t)
        store.record_attempt("x", ok=False, status="failed", error="boom", at=t.replace(hour=5))
        state = store.source_state("x")
        assert state is not None
        assert state.last_success_at == t and state.last_error == "boom"
        assert state.last_attempt_at == t.replace(hour=5)

        store.put("u", CacheEntry('"e"', "lm", "text/html", b"\x00body"))
        assert store.get("u") == CacheEntry('"e"', "lm", "text/html", b"\x00body")
        assert store.get("v") is None


def test_csv_guards_formulas_and_keeps_chinese() -> None:
    records: list[dict[str, object]] = [
        {"name": '=HYPERLINK("http://evil")', "price": "-5", "ok": True, "n": 3},
        {"name": "綠茶", "price": None, "ok": False, "n": None},
        {"name": "@cmd", "price": "+1", "ok": None, "n": -2},
    ]
    text = to_csv(records, ["name", "price", "ok", "n"])  # type: ignore[arg-type]
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[1] == ['\'=HYPERLINK("http://evil")', "-5", "true", "3"]
    assert rows[2] == ["綠茶", "", "false", ""]
    assert rows[3] == ["'@cmd", "+1", "", "-2"]
    data = json.loads(to_json(records, ["name", "n"]))  # type: ignore[arg-type]
    assert data[1] == {"name": "綠茶", "n": None}
