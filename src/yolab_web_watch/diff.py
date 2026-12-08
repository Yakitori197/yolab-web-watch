"""Compare two snapshots: added, removed and changed records."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from yolab_web_watch.parse import Record, Value, display_key


@dataclass(frozen=True)
class FieldChange:
    field: str
    old: Value
    new: Value


@dataclass(frozen=True)
class Change:
    kind: Literal["added", "removed", "changed"]
    key: str
    record: Record
    fields: tuple[FieldChange, ...] = ()

    @property
    def label(self) -> str:
        return display_key(self.key)


@dataclass
class DiffResult:
    added: list[Change] = field(default_factory=list[Change])
    removed: list[Change] = field(default_factory=list[Change])
    changed: list[Change] = field(default_factory=list[Change])

    @property
    def total(self) -> int:
        return len(self.added) + len(self.removed) + len(self.changed)

    def all(self) -> list[Change]:
        return [*self.changed, *self.added, *self.removed]

    def to_dict(self) -> dict[str, object]:
        def one(change: Change) -> dict[str, object]:
            item: dict[str, object] = {"key": change.label, "record": change.record}
            if change.fields:
                item["fields"] = [
                    {"field": f.field, "old": f.old, "new": f.new} for f in change.fields
                ]
            return item

        return {
            "counts": {
                "added": len(self.added),
                "removed": len(self.removed),
                "changed": len(self.changed),
            },
            "added": [one(c) for c in self.added],
            "removed": [one(c) for c in self.removed],
            "changed": [one(c) for c in self.changed],
        }


def compare(
    old: dict[str, Record],
    new: dict[str, Record],
    *,
    compare_fields: list[str],
    ignore_fields: list[str] | tuple[str, ...] = (),
) -> DiffResult:
    """Diff two keyed record sets.

    ``compare_fields`` should be the fields both snapshots were taken with, so
    adding a field to the config does not report every record as changed.
    """
    ignored = set(ignore_fields)
    fields = [f for f in compare_fields if f not in ignored]
    result = DiffResult()
    for key in sorted(new.keys() - old.keys()):
        result.added.append(Change("added", key, new[key]))
    for key in sorted(old.keys() - new.keys()):
        result.removed.append(Change("removed", key, old[key]))
    for key in sorted(old.keys() & new.keys()):
        before, after = old[key], new[key]
        changes = tuple(
            FieldChange(f, before.get(f), after.get(f))
            for f in fields
            if before.get(f) != after.get(f)
        )
        if changes:
            result.changed.append(Change("changed", key, after, changes))
    return result
