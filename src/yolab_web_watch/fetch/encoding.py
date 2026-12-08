"""Decode response bytes, with Big5 (Taiwan) pages in mind."""

from __future__ import annotations

import codecs
import re

# Taiwanese sites that say "big5" almost always mean Microsoft's cp950, which
# adds characters plain big5 lacks; decoding as big5 would fail on them.
_ALIASES = {"big5": "cp950", "big5-tw": "cp950", "csbig5": "cp950", "x-x-big5": "cp950"}
_META_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)
_CT_RE = re.compile(r"charset\s*=\s*[\"']?([A-Za-z0-9._:-]+)", re.IGNORECASE)
_BOMS = [
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
]


def normalise(name: str) -> str | None:
    name = name.strip().lower()
    name = _ALIASES.get(name, name)
    try:
        return codecs.lookup(name).name
    except LookupError:
        return None


def declared_encoding(body: bytes, content_type: str | None) -> str | None:
    for bom, name in _BOMS:
        if body.startswith(bom):
            return name
    if content_type:
        match = _CT_RE.search(content_type)
        if match and (name := normalise(match.group(1))):
            return name
    match = _META_RE.search(body[:4096])
    if match:
        return normalise(match.group(1).decode("ascii", "replace"))
    return None


def decode(body: bytes, content_type: str | None, override: str = "auto") -> tuple[str, str]:
    """Return ``(text, encoding_used)``.

    Order: explicit override, BOM, HTTP charset, ``<meta charset>``, then strict
    UTF-8, strict cp950, and finally UTF-8 with replacement characters.
    """
    if override != "auto":
        name = normalise(override) or override
        return body.decode(name, errors="replace"), name
    name = declared_encoding(body, content_type)
    if name:
        return body.decode(name, errors="replace"), name
    for candidate in ("utf-8", "cp950"):
        try:
            return body.decode(candidate), candidate
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace"), "utf-8 (lossy)"
