"""CSV / JSON export of a snapshot."""

from __future__ import annotations

import csv
import io
import json

from yolab_web_watch.parse import Record

# Excel and LibreOffice run cells starting with these as formulas. Scraped text
# is untrusted, so text cells are prefixed with a quote (OWASP CSV injection).
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES) and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def to_csv(records: list[Record], fields: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(fields)
    for record in records:
        writer.writerow([_csv_cell(record.get(f)) for f in fields])
    return buffer.getvalue()


def to_json(records: list[Record], fields: list[str]) -> str:
    rows = [{f: record.get(f) for f in fields} for record in records]
    return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
