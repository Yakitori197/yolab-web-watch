"""Shared fixtures. Nothing here touches the internet.

* ``Router`` scripts responses for :class:`httpx.MockTransport` (recorded /
  synthetic responses, including sequences such as 429 → 200).
* ``public_resolver`` pretends every hostname resolves to a public address, so
  the network policy can be exercised without DNS.
* Real-socket tests use the bundled ``DemoServer`` on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from yolab_web_watch.config import Config, LoadedConfig
from yolab_web_watch.redact import REDACTOR

FIXTURES = Path(__file__).parent / "fixtures"
PUBLIC_IP = "93.184.216.34"

Responder = httpx.Response | Callable[[httpx.Request], httpx.Response]


class Router:
    """Maps URLs to a queue of responses; the last one repeats."""

    def __init__(self) -> None:
        self.routes: dict[str, list[Responder]] = {}
        self.requests: list[httpx.Request] = []

    def add(self, url: str, *responses: Responder) -> Router:
        self.routes.setdefault(url, []).extend(responses)
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        queue = self.routes.get(url)
        if not queue:
            return httpx.Response(404, text="not found")
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        return item(request) if callable(item) else item

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]


@pytest.fixture
def router() -> Router:
    return Router()


async def public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


class Sleeper:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeper() -> Sleeper:
    return Sleeper()


@pytest.fixture(autouse=True)
def _fresh_redactor() -> Iterator[None]:
    saved = set(REDACTOR._secrets)  # pyright: ignore[reportPrivateUsage]
    yield
    REDACTOR._secrets = saved  # pyright: ignore[reportPrivateUsage]


def source_dict(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "shop",
        "url": "https://shop.example/items",
        "items": "ul.items > li",
        "key": ["sku"],
        "title_field": "name",
        "fields": {
            "sku": {"selector": ".sku", "label": "品號"},
            "name": {"selector": ".name", "label": "品名"},
            "price": {"selector": ".price", "type": "decimal", "label": "價格"},
        },
    }
    base.update(overrides)
    return base


def make_config(tmp_path: Path, **overrides: Any) -> LoadedConfig:
    raw: dict[str, Any] = {
        "sources": [source_dict()],
        "storage": {"path": "state.db"},
    }
    raw.update(overrides)
    return LoadedConfig(config=Config.model_validate(raw), path=tmp_path / "cfg.yaml")


def page(*items: tuple[str, str, str], next_href: str | None = None) -> str:
    lis = "".join(
        f'<li><span class="sku">{s}</span><b class="name">{n}</b><span class="price">{p}</span></li>'
        for s, n, p in items
    )
    nxt = f'<a class="next" href="{next_href}">next</a>' if next_href else ""
    return f'<html><body><ul class="items">{lis}</ul>{nxt}</body></html>'


def html(text: str, status: int = 200, **headers: str) -> httpx.Response:
    hdrs = {"content-type": "text/html; charset=utf-8", **headers}
    return httpx.Response(status, content=text.encode("utf-8"), headers=hdrs)


def run_async(coro: Any) -> Any:
    return asyncio.run(coro)
