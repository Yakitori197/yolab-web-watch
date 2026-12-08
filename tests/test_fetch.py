from __future__ import annotations

import email.utils
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import Router, Sleeper, html, public_resolver, run_async

from yolab_web_watch.fetch import (
    CacheEntry,
    Fetcher,
    FetchError,
    MemoryCache,
    RobotsDisallowedError,
)
from yolab_web_watch.fetch.http import FetchSettings, _retry_after
from yolab_web_watch.fetch.ratelimit import HostLimiter
from yolab_web_watch.netpolicy import NetworkPolicy

BASE = "https://shop.example"
ROBOTS_OK = httpx.Response(200, text="User-agent: *\nAllow: /\n")


def fetcher(router: Router, sleeper: Sleeper, **settings: object) -> Fetcher:
    params: dict[str, object] = {
        "user_agent": "yolab-web-watch/test (+https://example.invalid)",
        "robots_token": "yolab-web-watch",
        "retries": 3,
        "backoff_base_s": 1.0,
    }
    params.update(settings)
    return Fetcher(
        FetchSettings(**params),  # type: ignore[arg-type]
        NetworkPolicy(resolver=public_resolver),
        transport=router.transport(),
        sleep=sleeper,
        default_limits=(1000, 2),
    )


def fetch(f: Fetcher, url: str, **kw: bool) -> object:
    async def go() -> object:
        async with f:
            return await f.fetch(url, **kw)

    return run_async(go())


def test_sends_identifying_user_agent_and_gets_page(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/a", html("<p>hi</p>"))
    result = fetch(fetcher(router, sleeper), f"{BASE}/a")
    assert result.status == 200 and result.body == b"<p>hi</p>"  # type: ignore[attr-defined]
    ua = router.requests[-1].headers["user-agent"]
    assert ua.startswith("yolab-web-watch/") and "@" not in ua
    assert router.urls() == [f"{BASE}/robots.txt", f"{BASE}/a"]


def test_robots_disallow_means_page_is_never_requested(router: Router, sleeper: Sleeper) -> None:
    router.add(
        f"{BASE}/robots.txt",
        httpx.Response(200, text="User-agent: yolab-web-watch\nDisallow: /private\n"),
    )
    with pytest.raises(RobotsDisallowedError, match="disallows"):
        fetch(fetcher(router, sleeper), f"{BASE}/private/list")
    assert router.urls() == [f"{BASE}/robots.txt"]


def test_robots_wildcards_are_understood(router: Router, sleeper: Sleeper) -> None:
    router.add(
        f"{BASE}/robots.txt", httpx.Response(200, text="User-agent: *\nDisallow: /*?session=\n")
    )
    with pytest.raises(RobotsDisallowedError):
        fetch(fetcher(router, sleeper), f"{BASE}/list?session=1")


def test_robots_can_be_disabled_per_call(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/x", html("ok"))
    fetch(fetcher(router, sleeper), f"{BASE}/x", respect_robots=False)
    assert router.urls() == [f"{BASE}/x"]


def test_robots_404_allows_everything(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/x", html("ok"))  # robots.txt falls through to 404
    fetch(fetcher(router, sleeper), f"{BASE}/x")


@pytest.mark.parametrize("status", [500, 503])
def test_robots_server_error_disallows_everything(
    router: Router, sleeper: Sleeper, status: int
) -> None:
    router.add(f"{BASE}/robots.txt", httpx.Response(status))
    with pytest.raises(RobotsDisallowedError, match=r"robots.txt"):
        fetch(fetcher(router, sleeper, retries=1), f"{BASE}/x")
    assert f"{BASE}/x" not in router.urls()


def test_robots_unreachable_disallows(router: Router, sleeper: Sleeper) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    router.add(f"{BASE}/robots.txt", boom)
    with pytest.raises(RobotsDisallowedError, match="unreachable"):
        fetch(fetcher(router, sleeper, retries=0), f"{BASE}/x")


def test_robots_redirect_is_followed_and_cached(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", httpx.Response(301, headers={"location": "/r.txt"}))
    router.add(f"{BASE}/r.txt", httpx.Response(200, text="User-agent: *\nDisallow: /no\n"))
    router.add(f"{BASE}/yes", html("ok"))
    f = fetcher(router, sleeper)

    async def go() -> None:
        async with f:
            await f.fetch(f"{BASE}/yes")
            await f.fetch(f"{BASE}/yes")
            with pytest.raises(RobotsDisallowedError):
                await f.fetch(f"{BASE}/no")

    run_async(go())
    assert router.urls().count(f"{BASE}/robots.txt") == 1


def test_robots_redirect_loop_disallows(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", httpx.Response(302, headers={"location": "/robots.txt"}))
    with pytest.raises(RobotsDisallowedError, match="loop"):
        fetch(fetcher(router, sleeper), f"{BASE}/x")


def test_crawl_delay_slows_the_host(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", httpx.Response(200, text="User-agent: *\nCrawl-delay: 7\n"))
    router.add(f"{BASE}/a", html("a")).add(f"{BASE}/b", html("b"))
    f = fetcher(router, sleeper)

    async def go() -> None:
        async with f:
            await f.fetch(f"{BASE}/a")
            await f.fetch(f"{BASE}/b")

    run_async(go())
    assert any(s > 6 for s in sleeper.calls)


def test_429_with_retry_after_is_retried(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)
    router.add(f"{BASE}/x", httpx.Response(429, headers={"retry-after": "4"}), html("finally"))
    result = fetch(fetcher(router, sleeper), f"{BASE}/x")
    assert result.body == b"finally" and result.attempts == 2  # type: ignore[attr-defined]
    assert 4.0 in sleeper.calls


def test_retry_after_beyond_ceiling_gives_up(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)
    router.add(f"{BASE}/x", httpx.Response(503, headers={"retry-after": "3600"}))
    with pytest.raises(FetchError, match="exceeds max_retry_after_s"):
        fetch(fetcher(router, sleeper, max_retry_after_s=60), f"{BASE}/x")


def test_5xx_uses_exponential_backoff_then_gives_up(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)
    router.add(f"{BASE}/x", httpx.Response(502))
    with pytest.raises(FetchError, match=r"HTTP 502 \(gave up after 4 attempts\)"):
        fetch(fetcher(router, sleeper), f"{BASE}/x")
    backoffs = [s for s in sleeper.calls if s >= 1]
    assert len(backoffs) == 3
    assert 1 <= backoffs[0] < 1.5 and 2 <= backoffs[1] < 3 and 4 <= backoffs[2] < 6


def test_transport_errors_are_retried(router: Router, sleeper: Sleeper) -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return html("ok")

    router.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/x", flaky)
    assert fetch(fetcher(router, sleeper), f"{BASE}/x").attempts == 2  # type: ignore[attr-defined]


def test_4xx_is_not_retried(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/x", httpx.Response(403))
    with pytest.raises(FetchError, match="HTTP 403"):
        fetch(fetcher(router, sleeper), f"{BASE}/x")
    assert router.urls().count(f"{BASE}/x") == 1


def test_conditional_request_and_304_reuses_cache(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)

    def conditional(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, headers={"etag": '"v1"'})
        return html("body-v1", etag='"v1"', **{"last-modified": "Mon, 07 Dec 2026 10:00:00 GMT"})

    router.add(f"{BASE}/x", conditional)
    cache = MemoryCache()
    f = fetcher(router, sleeper)
    f.cache = cache

    async def go() -> tuple[object, object]:
        async with f:
            return await f.fetch(f"{BASE}/x"), await f.fetch(f"{BASE}/x")

    first, second = run_async(go())
    assert first.from_cache is False  # type: ignore[attr-defined]
    assert second.from_cache is True and second.status == 304  # type: ignore[attr-defined]
    assert second.body == b"body-v1"  # type: ignore[attr-defined]
    last = router.requests[-1].headers
    assert last["if-none-match"] == '"v1"'
    assert last["if-modified-since"] == "Mon, 07 Dec 2026 10:00:00 GMT"


def test_304_without_cache_is_an_error(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/x", httpx.Response(304))
    with pytest.raises(FetchError, match="304 without a cached copy"):
        fetch(fetcher(router, sleeper), f"{BASE}/x")


def test_redirect_to_internal_address_is_blocked(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)
    router.add(
        f"{BASE}/go",
        httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"}),
    )
    with pytest.raises(FetchError, match="blocked"):
        fetch(fetcher(router, sleeper), f"{BASE}/go")
    assert not any("169.254" in u for u in router.urls())


def test_redirects_followed_and_limited(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK)
    router.add(f"{BASE}/a", httpx.Response(301, headers={"location": "/b"}))
    router.add(f"{BASE}/b", html("landed"))
    result = fetch(fetcher(router, sleeper), f"{BASE}/a")
    assert result.final_url == f"{BASE}/b"  # type: ignore[attr-defined]

    loop = Router()
    loop.add(f"{BASE}/robots.txt", ROBOTS_OK)
    loop.add(f"{BASE}/l", httpx.Response(302, headers={"location": "/l"}))
    with pytest.raises(FetchError, match="more than 5 redirects"):
        fetch(fetcher(loop, sleeper), f"{BASE}/l")

    bare = Router()
    bare.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/n", httpx.Response(302))
    with pytest.raises(FetchError, match="without Location"):
        fetch(fetcher(bare, sleeper), f"{BASE}/n")


def test_oversized_response_is_rejected(router: Router, sleeper: Sleeper) -> None:
    router.add(f"{BASE}/robots.txt", ROBOTS_OK).add(f"{BASE}/big", html("x" * 20_000))
    with pytest.raises(FetchError, match="larger than"):
        fetch(fetcher(router, sleeper, max_bytes=10_000), f"{BASE}/big")


def test_retry_after_parsing() -> None:
    assert _retry_after(None) is None
    assert _retry_after("12") == 12.0
    assert _retry_after("soon") is None
    future = email.utils.format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 20 < (_retry_after(future) or 0) <= 30
    assert _retry_after("Mon, 01 Jan 2001 00:00:00") == 0.0


def test_host_limiter_spaces_requests() -> None:
    now = {"t": 0.0}
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now["t"] += seconds

    limiter = HostLimiter(rate_per_s=0.5, max_concurrency=1, clock=lambda: now["t"], sleep=sleep)

    async def go() -> None:
        for _ in range(3):
            async with limiter.slot():
                pass

    run_async(go())
    assert waits == [2.0, 2.0]
    limiter.slow_down(1.0)
    assert limiter.min_interval == 2.0


def test_cache_entry_roundtrip() -> None:
    cache = MemoryCache()
    entry = CacheEntry('"e"', None, "text/html", b"x")
    cache.put("u", entry)
    assert cache.get("u") == entry and cache.get("v") is None
