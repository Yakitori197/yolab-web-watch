"""The polite HTTP client.

Each call to :meth:`Fetcher.fetch` goes through, in order:

1. the network policy (no internal addresses) for every redirect hop;
2. robots.txt for the hop's origin (unless disabled for the source);
3. the per-host limiter (minimum gap + concurrency cap);
4. a conditional request (``If-None-Match`` / ``If-Modified-Since``) when a
   cached copy exists, reusing the cached body on ``304``;
5. retries with exponential backoff and jitter for 429, 5xx and transport
   errors, honouring ``Retry-After`` up to a configured ceiling.
"""

from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from protego import Protego

from yolab_web_watch.fetch.ratelimit import Clock, HostLimiter, Sleep
from yolab_web_watch.netpolicy import BlockedAddressError, NetworkPolicy

log = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_REDIRECTS = 5
ROBOTS_MAX_BYTES = 512_000


class FetchError(Exception):
    """A page could not be fetched (after retries, where applicable)."""


class RobotsDisallowedError(FetchError):
    """robots.txt does not allow this URL for our User-Agent."""


@dataclass(frozen=True)
class CacheEntry:
    etag: str | None
    last_modified: str | None
    content_type: str | None
    body: bytes


@dataclass(frozen=True)
class FetchResult:
    url: str
    final_url: str
    status: int
    body: bytes
    content_type: str | None
    from_cache: bool
    attempts: int


class HttpCache(Protocol):
    def get(self, url: str) -> CacheEntry | None: ...

    def put(self, url: str, entry: CacheEntry) -> None: ...


class MemoryCache:
    def __init__(self) -> None:
        self.entries: dict[str, CacheEntry] = {}

    def get(self, url: str) -> CacheEntry | None:
        return self.entries.get(url)

    def put(self, url: str, entry: CacheEntry) -> None:
        self.entries[url] = entry


@dataclass(frozen=True)
class FetchSettings:
    user_agent: str
    robots_token: str
    timeout_s: float = 15
    retries: int = 3
    backoff_base_s: float = 1.0
    max_retry_after_s: float = 120
    max_bytes: int = 5_000_000


@dataclass(frozen=True)
class _Response:
    status: int
    headers: httpx.Headers
    body: bytes


class _Robots:
    def __init__(self, parser: Protego | None, allow_all: bool, reason: str) -> None:
        self.parser = parser
        self.allow_all = allow_all
        self.reason = reason

    def allowed(self, url: str, token: str) -> bool:
        if self.parser is None:
            return self.allow_all
        return bool(self.parser.can_fetch(url, token))

    def crawl_delay(self, token: str) -> float | None:
        if self.parser is None:
            return None
        delay = self.parser.crawl_delay(token)
        return float(delay) if delay is not None else None


class Fetcher:
    def __init__(
        self,
        settings: FetchSettings,
        policy: NetworkPolicy,
        *,
        limits: dict[str, tuple[float, int]] | None = None,
        default_limits: tuple[float, int] = (0.5, 2),
        cache: HttpCache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.settings = settings
        self.policy = policy
        self.cache: HttpCache = cache if cache is not None else MemoryCache()
        self._limits = {k.lower(): v for k, v in (limits or {}).items()}
        self._default_limits = default_limits
        self._limiters: dict[str, HostLimiter] = {}
        self._robots: dict[str, _Robots] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}
        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not crypto
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=settings.timeout_s,
            follow_redirects=False,  # every hop is re-checked by hand
            trust_env=False,  # no proxies picked up from the environment
            headers={"User-Agent": settings.user_agent, "Accept-Encoding": "gzip, deflate"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Fetcher:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # -- public -----------------------------------------------------------

    async def fetch(self, url: str, *, respect_robots: bool = True) -> FetchResult:
        current = url
        attempts_total = 0
        for _hop in range(MAX_REDIRECTS + 1):
            await self._check_policy(current)
            if respect_robots:
                await self._check_robots(current)
            cached = self.cache.get(current)
            headers: dict[str, str] = {}
            if cached is not None:
                if cached.etag:
                    headers["If-None-Match"] = cached.etag
                if cached.last_modified:
                    headers["If-Modified-Since"] = cached.last_modified
            response, attempts = await self._request(current, headers, self.settings.max_bytes)
            attempts_total += attempts

            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    raise FetchError(f"{current}：重新導向缺少 Location 標頭")
                nxt = urljoin(current, location)
                log.debug("redirect %s -> %s", current, nxt)
                current = nxt
                continue
            if response.status == 304:
                if cached is None:
                    raise FetchError(f"{current}：收到 304，但本機沒有快取")
                return FetchResult(
                    url, current, 304, cached.body, cached.content_type, True, attempts_total
                )
            if 200 <= response.status < 300:
                content_type = response.headers.get("content-type")
                etag = response.headers.get("etag")
                last_modified = response.headers.get("last-modified")
                if etag or last_modified:
                    self.cache.put(
                        current, CacheEntry(etag, last_modified, content_type, response.body)
                    )
                return FetchResult(
                    url,
                    current,
                    response.status,
                    response.body,
                    content_type,
                    False,
                    attempts_total,
                )
            raise FetchError(f"{current}：HTTP {response.status}")
        raise FetchError(f"{url}：重新導向超過 {MAX_REDIRECTS} 次")

    # -- internals --------------------------------------------------------

    async def _check_policy(self, url: str) -> None:
        try:
            await self.policy.check(url)
        except BlockedAddressError as exc:
            raise FetchError(f"已封鎖：{exc}") from exc

    def _limiter(self, host: str) -> HostLimiter:
        host = host.lower()
        limiter = self._limiters.get(host)
        if limiter is None:
            rate, concurrency = self._limits.get(host, self._default_limits)
            limiter = HostLimiter(
                rate_per_s=rate, max_concurrency=concurrency, clock=self._clock, sleep=self._sleep
            )
            self._limiters[host] = limiter
        return limiter

    async def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}".lower()
        lock = self._robots_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            robots = self._robots.get(origin)
            if robots is None:
                robots = await self._load_robots(origin)
                self._robots[origin] = robots
                delay = robots.crawl_delay(self.settings.robots_token)
                if delay:
                    self._limiter(parts.hostname or "").slow_down(delay)
        if not robots.allowed(url, self.settings.robots_token):
            raise RobotsDisallowedError(f"robots.txt 不允許擷取 {url}（{robots.reason}）")

    async def _load_robots(self, origin: str) -> _Robots:
        """Fetch and parse robots.txt, following RFC 9309 for failures.

        4xx means "no rules" (allow all); 5xx or an unreachable server means
        "assume everything is disallowed" until the next run.
        """
        url = origin + "/robots.txt"
        try:
            for _hop in range(MAX_REDIRECTS + 1):
                await self._check_policy(url)
                response, _ = await self._request(url, {}, ROBOTS_MAX_BYTES)
                if response.status in (301, 302, 303, 307, 308) and response.headers.get(
                    "location"
                ):
                    url = urljoin(url, response.headers["location"])
                    continue
                break
            else:
                return _Robots(None, False, "robots.txt 重新導向迴圈，視為全部禁止")
        except FetchError as exc:
            log.warning("無法取得 %s 的 robots.txt：%s", origin, exc)
            return _Robots(None, False, "robots.txt 無法取得，視為全部禁止")
        if 200 <= response.status < 300:
            text = response.body.decode("utf-8", errors="replace")
            return _Robots(Protego.parse(text), True, "robots.txt 規則")
        if 400 <= response.status < 500:
            return _Robots(None, True, f"robots.txt 回應 HTTP {response.status}")
        return _Robots(None, False, f"robots.txt 回應 HTTP {response.status}，視為全部禁止")

    async def _request(
        self, url: str, headers: dict[str, str], max_bytes: int
    ) -> tuple[_Response, int]:
        host = urlsplit(url).hostname or ""
        limiter = self._limiter(host)
        attempt = 0
        while True:
            attempt += 1
            delay: float | None = None
            error: str
            try:
                async with limiter.slot():
                    response = await self._send(url, headers, max_bytes)
            except httpx.TransportError as exc:
                error = _transport_error(exc)
            else:
                if response.status not in RETRY_STATUSES:
                    return response, attempt
                error = f"HTTP {response.status}"
                delay = _retry_after(response.headers.get("retry-after"))
                if delay is not None and delay > self.settings.max_retry_after_s:
                    raise FetchError(
                        f"{url}：{error}，Retry-After 要求等待 {delay:.0f} 秒，"
                        f"超過 max_retry_after_s（{self.settings.max_retry_after_s:.0f} 秒）"
                    )
            if attempt > self.settings.retries:
                raise FetchError(f"{url}：{error}（嘗試 {attempt} 次後放棄）")
            if delay is None:
                base = self.settings.backoff_base_s * (2 ** (attempt - 1))
                wait = base + self._rng.uniform(0, base / 2)
            else:
                wait = delay
            log.info("%s：%s，%.1f 秒後第 %d 次重試", url, error, wait, attempt)
            await self._sleep(wait)

    async def _send(self, url: str, headers: dict[str, str], max_bytes: int) -> _Response:
        async with self._client.stream("GET", url, headers=headers) as response:
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise FetchError(f"{url}：回應超過 {max_bytes} 位元組上限")
                chunks.append(chunk)
            return _Response(response.status_code, response.headers, b"".join(chunks))


def _transport_error(exc: httpx.TransportError) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "連線逾時"
    if isinstance(exc, httpx.ConnectError):
        return "無法連線"
    return f"網路錯誤（{type(exc).__name__}）"


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())
