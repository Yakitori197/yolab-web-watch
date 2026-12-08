from __future__ import annotations

import codecs

import pytest
from conftest import FIXTURES, source_dict

from yolab_web_watch.config import SourceSpec
from yolab_web_watch.fetch.encoding import declared_encoding, decode, normalise
from yolab_web_watch.parse import convert, dedupe, display_key, parse_page, record_key


def spec(**overrides: object) -> SourceSpec:
    return SourceSpec.model_validate(source_dict(**overrides))


# -- encoding ---------------------------------------------------------------------


def test_big5_page_declared_in_meta_decodes_with_cp950() -> None:
    body = (FIXTURES / "news.big5.html").read_bytes()
    text, used = decode(body, "text/html")  # no charset in the header
    assert used == "cp950"
    assert "€12" in text and "碁盤" in text


def test_big5_page_parses_into_records() -> None:
    body = (FIXTURES / "news.big5.html").read_bytes()
    text, _ = decode(body, None)
    source = spec(
        items="ul.news li",
        key=["id"],
        title_field=None,
        fields={"id": {"selector": ".id"}, "title": {"selector": ".title"}},
    )
    records = parse_page(text, source, "https://n.example/").records
    assert records == [
        {"id": "A1", "title": "價格調整：每盒 €12"},
        {"id": "A2", "title": "碁盤與茶具特賣"},
    ]


def test_http_charset_wins_over_meta() -> None:
    body = "<meta charset='big5'><p>測試</p>".encode()
    text, used = decode(body, "text/html; charset=UTF-8")
    assert used == "utf-8" and "測試" in text


def test_bom_and_fallbacks() -> None:
    assert declared_encoding(codecs.BOM_UTF8 + b"x", "text/html; charset=big5") == "utf-8-sig"
    assert declared_encoding(codecs.BOM_UTF16_LE + b"x", None) == "utf-16"
    # undeclared: strict UTF-8 first, then cp950
    assert decode("無宣告".encode(), None)[1] == "utf-8"
    assert decode("無宣告".encode("cp950"), None)[1] == "cp950"
    # neither decodes cleanly: lossy UTF-8, flagged
    text, used = decode(b"\x80\xfa\x80\xff", None)
    assert used == "utf-8 (lossy)" and "�" in text


def test_unknown_declared_charset_is_ignored_and_override_wins() -> None:
    assert declared_encoding(b"<p>x</p>", "text/html; charset=martian") is None
    assert normalise("Big5") == "cp950"
    text, used = decode("強制".encode("cp950"), "text/html; charset=utf-8", override="big5")
    assert used == "cp950" and text == "強制"


# -- parsing ------------------------------------------------------------------------


def test_parse_shop_fixture() -> None:
    html = (FIXTURES / "shop.html").read_text(encoding="utf-8")
    source = spec(
        fields={
            "sku": {"selector": ".sku"},
            "name": {"selector": ".name"},
            "price": {"selector": ".price", "type": "decimal"},
            "stock": {"selector": ".stock", "attr": "data-qty", "type": "int"},
            "hot": {"selector": ".hot", "type": "bool"},
        },
        next_page="a.next",
    )
    result = parse_page(html, source, "https://shop.example/items")
    first = result.records[0]
    assert first == {"sku": "A-1", "name": "綠茶 禮盒", "price": "1290", "stock": 5, "hot": True}
    # unparseable price → None + warning; missing optional field → None
    assert result.records[1]["price"] is None and result.records[1]["hot"] is None
    assert any("no number" in w for w in result.warnings)
    # item without the key field is skipped
    assert any("required field 'sku' not found" in w for w in result.warnings)
    assert len(result.records) == 3  # includes the duplicate, deduped later
    assert result.next_url == "https://shop.example/items?page=2"


def test_selector_that_matches_nothing_gives_no_records() -> None:
    result = parse_page("<html><p>redesigned</p></html>", spec(), "https://x.example/")
    assert result.records == [] and result.next_url is None


def test_attribute_missing_and_list_attribute() -> None:
    source = spec(
        fields={
            "sku": {"selector": ".sku"},
            "cls": {"selector": ".sku", "attr": "class"},
            "nope": {"selector": ".sku", "attr": "data-x"},
        },
        title_field=None,
    )
    html = '<ul class="items"><li><span class="sku a b">K</span></li></ul>'
    assert parse_page(html, source, "https://x.example/").records == [
        {"sku": "K", "cls": "sku a b", "nope": None}
    ]


@pytest.mark.parametrize(
    ("raw", "kind", "value", "problem"),
    [
        ("NT$ 1,290", "int", 1290, None),
        ("12.5", "int", None, "not a whole number"),
        ("1,290.50 元", "decimal", "1290.5", None),
        ("1290.00", "decimal", "1290", None),
        ("-3", "decimal", "-3", None),
        ("免費", "decimal", None, "no number"),
        ("售完", "bool", False, None),
        ("Yes", "bool", True, None),
        ("maybe", "bool", None, "as bool"),
        ("text", "str", "text", None),
        (None, "int", None, None),
    ],
)
def test_convert(raw: str | None, kind: str, value: object, problem: str | None) -> None:
    got, issue = convert(raw, kind)
    assert got == value
    assert (issue is None) if problem is None else (problem in (issue or ""))


def test_keys_and_dedupe() -> None:
    records = [{"a": "1", "b": None}, {"a": "1", "b": None}, {"a": "2", "b": "x"}]
    keyed, warnings = dedupe(records, ["a", "b"])
    assert len(keyed) == 2 and len(warnings) == 1
    key = record_key({"a": "2", "b": "x"}, ["a", "b"])
    assert display_key(key) == "2 / x"
    assert display_key(record_key({"a": "1", "b": None}, ["a", "b"])) == "1 / "
    assert display_key("not json") == "not json"
