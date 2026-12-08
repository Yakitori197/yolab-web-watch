"""Turn HTML into normalised records using CSS selectors."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from yolab_web_watch.config import FieldSpec, SourceSpec

Value = str | int | bool | None
Record = dict[str, Value]

_WS_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+")
_TRUE = {"true", "yes", "y", "1", "on", "是", "有", "有貨", "in stock"}
_FALSE = {"false", "no", "n", "0", "off", "否", "無", "缺貨", "售完", "out of stock", "sold out"}


class ParseError(Exception):
    """The page did not have the structure the source config expects."""


@dataclass
class PageResult:
    records: list[Record]
    next_url: str | None
    warnings: list[str] = field(default_factory=list[str])


def text_of(tag: Tag) -> str:
    return _WS_RE.sub(" ", tag.get_text(" ")).strip()


def convert(raw: str | None, kind: str) -> tuple[Value, str | None]:
    """Convert a raw string to the field type. Returns ``(value, problem)``."""
    if raw is None:
        return None, None
    if kind == "str":
        return raw, None
    if kind == "bool":
        lowered = raw.strip().lower()
        if lowered in _TRUE:
            return True, None
        if lowered in _FALSE:
            return False, None
        return None, f"cannot read {raw!r} as bool"
    match = _NUMBER_RE.search(raw)
    if not match:
        return None, f"no number in {raw!r}"
    digits = match.group(0).replace(",", "")
    if kind == "int":
        try:
            number = Decimal(digits)
        except InvalidOperation:  # pragma: no cover - the regex only admits numbers
            return None, f"cannot read {raw!r} as int"
        if number != number.to_integral_value():
            return None, f"{raw!r} is not a whole number"
        return int(number), None
    # decimal: stored as a canonical string so 1290 == 1290.00
    number = Decimal(digits)
    text = format(number.normalize(), "f")
    return text, None


def extract_field(item: Tag, spec: FieldSpec) -> str | None:
    target = item.select_one(spec.selector)
    if target is None:
        return None
    if spec.attr:
        value = target.get(spec.attr)
        if value is None:
            return None
        if isinstance(value, list):
            value = " ".join(value)
        return _WS_RE.sub(" ", str(value)).strip()
    return text_of(target)


def parse_page(html: str, source: SourceSpec, page_url: str) -> PageResult:
    soup = BeautifulSoup(html, "html.parser")
    items = soup.select(source.items)
    warnings: list[str] = []
    records: list[Record] = []
    for index, item in enumerate(items, start=1):
        record: Record = {}
        skip_reason: str | None = None
        for name, spec in source.fields.items():
            raw = extract_field(item, spec)
            if raw is None or raw == "":
                if spec.required or name in source.key:
                    skip_reason = f"item {index}: required field {name!r} not found"
                    break
                record[name] = None
                continue
            value, problem = convert(raw, spec.type)
            if problem:
                warnings.append(f"item {index}, field {name!r}: {problem}")
            record[name] = value
        if skip_reason:
            warnings.append(skip_reason + " (item skipped)")
            continue
        records.append(record)

    next_url: str | None = None
    if source.next_page:
        link = soup.select_one(source.next_page)
        href = link.get("href") if link is not None else None
        if isinstance(href, str) and href.strip():
            next_url = urljoin(page_url, href.strip())
    return PageResult(records, next_url, warnings)


def record_key(record: Record, key_fields: list[str]) -> str:
    """Stable string key; JSON keeps multi-field keys unambiguous."""
    return json.dumps([record.get(k) for k in key_fields], ensure_ascii=False)


def dedupe(records: list[Record], key_fields: list[str]) -> tuple[dict[str, Record], list[str]]:
    """Index records by key. The first occurrence wins; later ones are reported."""
    indexed: dict[str, Record] = {}
    warnings: list[str] = []
    for record in records:
        key = record_key(record, key_fields)
        if key in indexed:
            warnings.append(f"duplicate key {display_key(key)}: later occurrence ignored")
            continue
        indexed[key] = record
    return indexed, warnings


def display_key(key: str) -> str:
    try:
        values = json.loads(key)
    except ValueError:
        return key
    if isinstance(values, list):
        items: list[object] = values  # pyright: ignore[reportUnknownVariableType]
        return " / ".join("" if v is None else str(v) for v in items)
    return key  # pragma: no cover - keys are always JSON lists
