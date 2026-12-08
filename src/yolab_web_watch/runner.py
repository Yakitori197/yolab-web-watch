"""Orchestration: fetch → parse → snapshot → diff → notify, per source."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from yolab_web_watch.config import Config, LoadedConfig, SourceSpec
from yolab_web_watch.diff import DiffResult, compare
from yolab_web_watch.fetch.encoding import decode
from yolab_web_watch.fetch.http import Fetcher, FetchError, FetchSettings
from yolab_web_watch.fetch.ratelimit import Sleep
from yolab_web_watch.netpolicy import NetworkPolicy, Resolver
from yolab_web_watch.notify import Delivery, Notifier, build_message
from yolab_web_watch.parse import ParseError, Record, dedupe, parse_page
from yolab_web_watch.redact import REDACTOR
from yolab_web_watch.store import Store, utcnow

log = logging.getLogger(__name__)


@dataclass
class SourceOutcome:
    name: str
    status: str  # "changed", "unchanged", "baseline", "skipped", "failed"
    detail: str = ""
    pages: int = 0
    cached_pages: int = 0
    records: int = 0
    snapshot_id: int | None = None
    diff: DiffResult | None = None
    warnings: list[str] = field(default_factory=list[str])
    next_due: datetime | None = None
    message: str | None = None
    deliveries: list[Delivery] = field(default_factory=list[Delivery])

    @property
    def failed(self) -> bool:
        return self.status == "failed"


@dataclass
class _Collected:
    records: dict[str, Record]
    pages: int
    cached_pages: int
    warnings: list[str]


def build_fetcher(
    config: Config,
    store: Store,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
    sleep: Sleep | None = None,
) -> Fetcher:
    d = config.defaults
    settings = FetchSettings(
        user_agent=config.user_agent.header(),
        robots_token=config.user_agent.product,
        timeout_s=d.timeout_s,
        retries=d.retries,
        backoff_base_s=d.backoff_base_s,
        max_retry_after_s=d.max_retry_after_s,
        max_bytes=d.max_bytes,
    )
    policy = NetworkPolicy(allow_loopback=config.network.allow_loopback, resolver=resolver)
    kwargs: dict[str, object] = {}
    if sleep is not None:
        kwargs["sleep"] = sleep
    return Fetcher(
        settings,
        policy,
        limits={h: (v.rate_per_s, v.max_concurrency) for h, v in config.hosts.items()},
        default_limits=(d.per_host.rate_per_s, d.per_host.max_concurrency),
        cache=store,
        transport=transport,
        **kwargs,  # type: ignore[arg-type]
    )


async def collect(fetcher: Fetcher, config: Config, source: SourceSpec) -> _Collected:
    """Fetch every page of a source and return keyed, de-duplicated records."""
    url: str | None = source.url
    limit = config.max_pages(source)
    visited: set[str] = set()
    records: list[Record] = []
    warnings: list[str] = []
    pages = cached = 0
    while url is not None and pages < limit:
        if url in visited:
            warnings.append(f"分頁回到已擷取的網址 {url}，停止翻頁")
            break
        visited.add(url)
        result = await fetcher.fetch(url, respect_robots=config.respects_robots(source))
        text, encoding = decode(result.body, result.content_type, source.encoding)
        if encoding.endswith("(lossy)"):
            warnings.append(f"第 {pages + 1} 頁：無法判斷編碼，以 UTF-8 解碼，可能有缺字")
        page = parse_page(text, source, result.final_url)
        pages += 1
        cached += int(result.from_cache)
        records.extend(page.records)
        warnings.extend(f"第 {pages} 頁：{w}" for w in page.warnings)
        url = page.next_url
    if url is not None and pages >= limit:
        warnings.append(f"已達頁數上限 max_pages={limit}，之後的頁面沒有擷取")
    if not records and not source.allow_empty:
        # Never store an empty snapshot by accident: it would report every
        # existing record as removed.
        raise ParseError(
            f"找不到任何資料（items 選擇器 {source.items!r} 沒有對到可用的項目），"
            "本次不儲存快照；若清單本來就可能是空的，請設定 allow_empty: true"
        )
    keyed, dup_warnings = dedupe(records, source.key)
    return _Collected(keyed, pages, cached, warnings + dup_warnings)


def is_due(store: Store, source: SourceSpec, now: datetime) -> tuple[bool, datetime | None]:
    state = store.source_state(source.name)
    if state is None or state.last_attempt_at is None:
        return True, None
    next_due = state.last_attempt_at + timedelta(seconds=source.interval)
    return now >= next_due, next_due


async def _collect_safe(
    fetcher: Fetcher, config: Config, source: SourceSpec
) -> _Collected | FetchError | ParseError:
    try:
        return await collect(fetcher, config, source)
    except (FetchError, ParseError) as exc:
        return exc


def _finish(
    loaded: LoadedConfig,
    store: Store,
    source: SourceSpec,
    got: _Collected | FetchError | ParseError,
    now: datetime,
) -> SourceOutcome:
    """Store and diff one source. Runs sequentially, in config order, so
    snapshot ids are deterministic even though fetching is concurrent."""
    config = loaded.config
    if isinstance(got, FetchError | ParseError):
        detail = REDACTOR(str(got))
        store.record_attempt(source.name, ok=False, status="failed", error=detail, at=now)
        return SourceOutcome(source.name, "failed", detail)

    fields = list(source.fields)
    previous = store.latest(source.name)
    diff: DiffResult | None = None
    if previous is None:
        status = "baseline"
        counts = None
        if config.notify.on_first_run:
            diff = compare({}, got.records, compare_fields=fields)
    else:
        shared = [f for f in fields if f in previous.fields]
        diff = compare(
            store.records(previous.id),
            got.records,
            compare_fields=shared,
            ignore_fields=source.ignore_fields,
        )
        status = "changed" if diff.total else "unchanged"
        counts = (len(diff.added), len(diff.removed), len(diff.changed))

    snapshot_id = store.save_snapshot(
        source.name,
        got.records,
        fields=fields,
        pages=got.pages,
        counts=counts,
        warnings=got.warnings,
        created_at=now,
    )
    store.prune(source.name, config.storage.keep_snapshots)
    store.record_attempt(source.name, ok=True, status=status, error=None, at=now)

    outcome = SourceOutcome(
        source.name,
        status,
        pages=got.pages,
        cached_pages=got.cached_pages,
        records=len(got.records),
        snapshot_id=snapshot_id,
        diff=diff,
        warnings=got.warnings,
    )
    if diff is not None and diff.total and source.notify:
        outcome.message = build_message(source, diff, config.notify.max_items)
    return outcome


async def run_async(
    loaded: LoadedConfig,
    store: Store,
    *,
    only: list[str] | None = None,
    force: bool = False,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
    sleep: Sleep | None = None,
) -> list[SourceOutcome]:
    config = loaded.config
    now = now or utcnow()
    sources = [config.source(n) for n in only] if only else list(config.sources)
    outcomes: dict[str, SourceOutcome] = {}
    due: list[SourceSpec] = []
    for source in sources:
        ready, next_due = is_due(store, source, now)
        if ready or force:
            due.append(source)
        else:
            outcomes[source.name] = SourceOutcome(
                source.name, "skipped", "尚未到期", next_due=next_due
            )
    async with build_fetcher(
        config, store, transport=transport, resolver=resolver, sleep=sleep
    ) as fetcher:
        collected = await asyncio.gather(*(_collect_safe(fetcher, config, s) for s in due))
    for source, got in zip(due, collected, strict=True):
        outcomes[source.name] = _finish(loaded, store, source, got, now)
    return [outcomes[s.name] for s in sources]


def run(
    loaded: LoadedConfig,
    store: Store,
    *,
    only: list[str] | None = None,
    force: bool = False,
    send: bool = False,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    notify_transport: httpx.BaseTransport | None = None,
    resolver: Resolver | None = None,
    sleep: Sleep | None = None,
) -> list[SourceOutcome]:
    notifier = Notifier(loaded.config.notify, env=env, transport=notify_transport)
    outcomes = asyncio.run(
        run_async(
            loaded,
            store,
            only=only,
            force=force,
            now=now,
            transport=transport,
            resolver=resolver,
            sleep=sleep,
        )
    )
    for outcome in outcomes:
        if outcome.message:
            outcome.deliveries = notifier.deliver(outcome.message, send=send)
    return outcomes
