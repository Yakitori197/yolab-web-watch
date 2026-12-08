from __future__ import annotations

import json
import logging

import httpx
import pytest
from conftest import source_dict

from yolab_web_watch.config import NotifySpec, SourceSpec
from yolab_web_watch.diff import compare
from yolab_web_watch.notify import (
    DISCORD_LIMIT,
    LINE_PUSH_URL,
    Notifier,
    build_message,
    split_message,
)
from yolab_web_watch.parse import record_key
from yolab_web_watch.redact import REDACTOR, RedactingFilter, Redactor

WEBHOOK = "https://discord.com/api/webhooks/123456/SuperSecretWebhookToken"
LINE_TOKEN = "line-channel-access-token-very-secret"
LINE_TO = "Uabcdef0123456789secretuser"
ENV = {"YWW_DISCORD_WEBHOOK": WEBHOOK, "YWW_LINE_TOKEN": LINE_TOKEN, "YWW_LINE_TO": LINE_TO}


def source() -> SourceSpec:
    return SourceSpec.model_validate(source_dict())


def keyed(*records: dict[str, object]) -> dict[str, dict[str, object]]:
    return {record_key(r, ["sku"]): r for r in records}  # type: ignore[arg-type]


def sample_diff():  # type: ignore[no-untyped-def]
    old = keyed(
        {"sku": "T1", "name": "烏龍茶", "price": "450"},
        {"sku": "T2", "name": "陶壺", "price": "1280"},
    )
    new = keyed(
        {"sku": "T1", "name": "烏龍茶", "price": "399"},
        {"sku": "T3", "name": "茶盤", "price": "950"},
    )
    return compare(old, new, compare_fields=["sku", "name", "price"])  # type: ignore[arg-type]


def spec(discord: bool = False, line: bool = False) -> NotifySpec:
    return NotifySpec.model_validate({"discord": {"enabled": discord}, "line": {"enabled": line}})


def test_message_format() -> None:
    message = build_message(source(), sample_diff(), max_items=20)
    assert message.splitlines() == [
        "[yolab-web-watch] shop：變動 1、新增 1、刪除 1",
        "~ 烏龍茶 (T1)：價格 450 → 399",
        "+ 茶盤 (T3)：價格 950",
        "- 陶壺 (T2)",
    ]


def test_message_truncates_and_sanitises() -> None:
    records = [{"sku": f"S{i}", "name": "x\x07" + "長" * 200, "price": None} for i in range(30)]
    diff = compare({}, keyed(*records), compare_fields=["sku"])  # type: ignore[arg-type]
    message = build_message(source(), diff, max_items=5)
    lines = message.splitlines()
    assert len(lines) == 7 and "另有 25 筆" in lines[-1]
    assert "\x07" not in message and "…" in lines[1]


def test_bool_and_none_values_are_readable() -> None:
    src = SourceSpec.model_validate(
        source_dict(
            fields={"sku": {"selector": ".s"}, "ok": {"selector": ".o", "type": "bool"}},
            title_field=None,
        )
    )
    diff = compare(
        keyed({"sku": "A", "ok": True}),
        keyed({"sku": "A", "ok": None}),
        compare_fields=["ok"],  # type: ignore[arg-type]
    )
    assert "ok 是 → (空)" in build_message(src, diff, 10)


def test_split_message_respects_limits() -> None:
    text = "\n".join(["a" * 900] * 5 + ["b" * 4500])
    chunks = split_message(text, DISCORD_LIMIT)
    assert all(len(c) <= DISCORD_LIMIT for c in chunks)
    assert "".join(c.replace("\n", "") for c in chunks) == text.replace("\n", "")
    assert split_message("short", 100) == ["short"]


def test_dry_run_is_default_and_sends_nothing() -> None:
    def explode(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network used in dry-run")

    notifier = Notifier(
        spec(discord=True, line=True), env=ENV, transport=httpx.MockTransport(explode)
    )
    assert [d.status for d in notifier.deliver("hi", send=False)] == ["dry-run"]
    off = Notifier(spec(), env=ENV)
    assert off.deliver("hi", send=True)[0].status == "skipped"


def test_discord_and_line_payloads() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204 if "discord" in str(request.url) else 200)

    notifier = Notifier(
        spec(discord=True, line=True), env=ENV, transport=httpx.MockTransport(handler)
    )
    results = notifier.deliver("價格變動 @everyone", send=True)
    assert [(d.channel, d.status) for d in results] == [("discord", "sent"), ("line", "sent")]
    discord, line = seen
    body = json.loads(discord.content)
    assert body["allowed_mentions"] == {"parse": []}
    assert str(line.url) == LINE_PUSH_URL
    assert line.headers["authorization"] == f"Bearer {LINE_TOKEN}"
    assert line.headers["x-line-retry-key"]
    assert json.loads(line.content)["to"] == LINE_TO


def test_line_batches_at_most_five_messages() -> None:
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(len(json.loads(request.content)["messages"]))
        return httpx.Response(200)

    notifier = Notifier(spec(line=True), env=ENV, transport=httpx.MockTransport(handler))
    text = "\n".join(["x" * 4999] * 7)
    assert notifier.deliver(text, send=True)[0].detail == "7 message(s)"
    assert seen == [5, 2]


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "YWW_DISCORD_WEBHOOK is not set"),
        (
            {"YWW_DISCORD_WEBHOOK": "https://evil.example/api/webhooks/1/x"},
            "is not a https://discord.com",
        ),
        (
            {"YWW_DISCORD_WEBHOOK": "http://discord.com/api/webhooks/1/x"},
            "is not a https://discord.com",
        ),
    ],
)
def test_discord_config_problems(env: dict[str, str], message: str) -> None:
    result = Notifier(spec(discord=True), env=env).deliver("x", send=True)[0]
    assert result.status == "failed" and message in result.detail


def test_http_errors_never_leak_credentials(caplog: pytest.LogCaptureFixture) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        if "discord" in str(request.url):
            raise httpx.ConnectError(f"cannot reach {request.url}", request=request)
        return httpx.Response(401, text=f"bad token {LINE_TOKEN}")

    # Same wiring as the CLI: the redacting filter sits on the handler, and at
    # DEBUG level httpx itself logs every request URL (the webhook token!).
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(RedactingFilter())
    notifier = Notifier(spec(discord=True, line=True), env=ENV, transport=httpx.MockTransport(fail))
    results = notifier.deliver("hello", send=True)
    assert [d.status for d in results] == ["failed", "failed"]
    everything = caplog.text + " ".join(d.detail for d in results)
    for secret in (WEBHOOK, "SuperSecretWebhookToken", LINE_TOKEN, LINE_TO):
        assert secret not in everything
    assert "LINE returned HTTP 401" in everything


def test_redactor_masks_known_and_shaped_secrets() -> None:
    r = Redactor()
    r.add("abc")  # too short to be worth masking (would mangle normal text)
    r.add("my-long-secret")
    text = r(
        "x my-long-secret y https://discordapp.com/api/webhooks/1/tok "
        "Authorization: Bearer abc.def abc"
    )
    assert text == "x *** y https://discordapp.com/api/webhooks/*** Authorization: Bearer *** abc"


def test_redacting_filter_rewrites_records_and_tracebacks() -> None:
    REDACTOR.add("filter-secret-value")
    record = logging.LogRecord(
        "t", logging.ERROR, __file__, 1, "token %s", ("filter-secret-value",), None
    )
    try:
        raise RuntimeError("inner filter-secret-value")
    except RuntimeError:
        import sys

        record.exc_info = sys.exc_info()
    assert RedactingFilter().filter(record)
    assert "filter-secret-value" not in record.getMessage()
    assert "inner ***" in record.getMessage() and record.exc_info is None
