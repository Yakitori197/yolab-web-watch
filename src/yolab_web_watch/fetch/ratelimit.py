"""Per-host politeness: a minimum gap between requests plus a concurrency cap."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


class HostLimiter:
    def __init__(
        self,
        *,
        rate_per_s: float,
        max_concurrency: int,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.min_interval = 1.0 / rate_per_s
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._lock = asyncio.Lock()
        self._next_at = 0.0
        self._clock = clock
        self._sleep = sleep

    def slow_down(self, min_interval: float) -> None:
        """Honour a robots.txt Crawl-delay that is stricter than the config."""
        self.min_interval = max(self.min_interval, min_interval)

    @asynccontextmanager
    async def slot(self) -> AsyncGenerator[None]:
        async with self._semaphore:
            async with self._lock:
                now = self._clock()
                wait = self._next_at - now
                if wait > 0:
                    await self._sleep(wait)
                    now = self._clock()
                self._next_at = max(now, self._next_at) + self.min_interval
            yield
