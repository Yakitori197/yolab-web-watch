"""Notifications: message formatting plus optional Discord / LINE delivery.

Nothing is sent unless the caller passes ``send=True`` (CLI: ``run --send``).
Credentials are read from environment variables only and are registered with
the redactor before any request, so they never reach logs or reports.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from yolab_web_watch.config import NotifySpec, SourceSpec
from yolab_web_watch.diff import Change, DiffResult
from yolab_web_watch.parse import Value
from yolab_web_watch.redact import REDACTOR, Redactor

log = logging.getLogger(__name__)

DISCORD_LIMIT = 2000
LINE_LIMIT = 5000
LINE_MAX_MESSAGES = 5
LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
_DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_VALUE_MAX = 120


class NotifyError(Exception):
    pass


def _fmt(value: Value) -> str:
    if value is None:
        return "(空)"
    if isinstance(value, bool):
        return "是" if value else "否"
    text = _CONTROL_RE.sub("", str(value))
    return text if len(text) <= _VALUE_MAX else text[: _VALUE_MAX - 1] + "…"


def _title(change: Change, source: SourceSpec) -> str:
    key = _fmt(change.label)
    if source.title_field:
        title = change.record.get(source.title_field)
        if title not in (None, "") and str(title) != change.label:
            return f"{_fmt(title)} ({key})"
    return key


def _label(source: SourceSpec, name: str) -> str:
    spec = source.fields.get(name)
    return spec.label if spec and spec.label else name


def change_lines(diff: DiffResult, source: SourceSpec) -> list[str]:
    lines: list[str] = []
    for change in diff.changed:
        parts = [f"{_label(source, f.field)} {_fmt(f.old)} → {_fmt(f.new)}" for f in change.fields]
        lines.append(f"~ {_title(change, source)}：" + "，".join(parts))
    for change in diff.added:
        lines.append(f"+ {_title(change, source)}" + _summary(change, source))
    for change in diff.removed:
        lines.append(f"- {_title(change, source)}")
    return lines


def _summary(change: Change, source: SourceSpec) -> str:
    skip = {*source.key, source.title_field}
    shown = [
        f"{_label(source, name)} {_fmt(value)}"
        for name, value in change.record.items()
        if name not in skip and value is not None
    ][:3]
    return ("：" + "，".join(shown)) if shown else ""


def build_message(source: SourceSpec, diff: DiffResult, max_items: int) -> str:
    header = (
        f"[yolab-web-watch] {source.name}：變動 {len(diff.changed)}、"
        f"新增 {len(diff.added)}、刪除 {len(diff.removed)}"
    )
    lines = change_lines(diff, source)
    body = lines[:max_items]
    if len(lines) > max_items:
        body.append(f"…另有 {len(lines) - max_items} 筆，請用 `diff --source {source.name}` 查看")
    return "\n".join([header, *body])


def split_message(text: str, limit: int) -> list[str]:
    """Split on line boundaries so each chunk fits the channel's limit."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


@dataclass(frozen=True)
class Delivery:
    channel: str
    status: str  # "dry-run", "sent", "skipped", "failed"
    detail: str = ""


class Notifier:
    def __init__(
        self,
        spec: NotifySpec,
        *,
        env: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        redactor: Redactor = REDACTOR,
        timeout_s: float = 15,
    ) -> None:
        self.spec = spec
        self._env = os.environ if env is None else env
        self._redact = redactor
        self._transport = transport
        self._timeout = timeout_s
        # Register secrets up front so even a config error message is masked.
        for name in self._secret_envs():
            redactor.add(self._env.get(name))

    def _secret_envs(self) -> list[str]:
        names: list[str] = []
        if self.spec.discord.enabled:
            names.append(self.spec.discord.webhook_env)
        if self.spec.line.enabled:
            names += [self.spec.line.token_env, self.spec.line.to_env]
        return names

    def channels(self) -> list[str]:
        return [
            name
            for name, on in (
                ("discord", self.spec.discord.enabled),
                ("line", self.spec.line.enabled),
            )
            if on
        ]

    def deliver(self, message: str, *, send: bool) -> list[Delivery]:
        if not send:
            return [Delivery("console", "dry-run")]
        if not self.channels():
            return [Delivery("console", "skipped", "no channel enabled in notify config")]
        results: list[Delivery] = []
        for channel in self.channels():
            try:
                count = self._discord(message) if channel == "discord" else self._line(message)
                results.append(Delivery(channel, "sent", f"{count} message(s)"))
            except NotifyError as exc:
                detail = self._redact(str(exc))
                log.error("%s notification failed: %s", channel, detail)
                results.append(Delivery(channel, "failed", detail))
        return results

    def _client(self) -> httpx.Client:
        return httpx.Client(transport=self._transport, timeout=self._timeout, trust_env=False)

    def _require(self, name: str) -> str:
        value = self._env.get(name, "").strip()
        if not value:
            raise NotifyError(f"environment variable {name} is not set")
        return value

    def _discord(self, message: str) -> int:
        url = self._require(self.spec.discord.webhook_env)
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or (parts.hostname or "") not in _DISCORD_HOSTS
            or not parts.path.startswith("/api/webhooks/")
        ):
            raise NotifyError(
                f"{self.spec.discord.webhook_env} is not a https://discord.com/api/webhooks/ URL"
            )
        chunks = split_message(message, DISCORD_LIMIT)
        with self._client() as client:
            for chunk in chunks:
                # allowed_mentions: scraped text must not be able to ping @everyone.
                payload: dict[str, object] = {
                    "content": chunk,
                    "allowed_mentions": {"parse": []},
                }
                try:
                    response = client.post(url, json=payload)
                except httpx.HTTPError as exc:
                    raise NotifyError(f"Discord request failed: {type(exc).__name__}") from None
                if response.status_code >= 300:
                    raise NotifyError(f"Discord returned HTTP {response.status_code}")
        return len(chunks)

    def _line(self, message: str) -> int:
        token = self._require(self.spec.line.token_env)
        to = self._require(self.spec.line.to_env)
        chunks = split_message(message, LINE_LIMIT)
        batches = [
            chunks[i : i + LINE_MAX_MESSAGES] for i in range(0, len(chunks), LINE_MAX_MESSAGES)
        ]
        with self._client() as client:
            for batch in batches:
                payload = {"to": to, "messages": [{"type": "text", "text": c} for c in batch]}
                headers = {
                    "Authorization": f"Bearer {token}",
                    # Lets LINE de-duplicate if this request is ever retried.
                    "X-Line-Retry-Key": str(uuid.uuid4()),
                }
                try:
                    response = client.post(LINE_PUSH_URL, json=payload, headers=headers)
                except httpx.HTTPError as exc:
                    raise NotifyError(f"LINE request failed: {type(exc).__name__}") from None
                if response.status_code >= 300:
                    raise NotifyError(f"LINE returned HTTP {response.status_code}")
        return len(chunks)
