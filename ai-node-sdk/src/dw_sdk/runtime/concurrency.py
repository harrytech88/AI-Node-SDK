"""Bounded concurrency, deadlines, cancellation, and shutdown primitives."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from dw_sdk.errors.base import concurrency_error, timeout_error


@dataclass(frozen=True)
class Deadline:
    deadline_at: datetime

    @classmethod
    def after(cls, seconds: float) -> Deadline:
        return cls(datetime.now(UTC) + timedelta(seconds=seconds))

    def remaining(self) -> float:
        return max(0.0, (self.deadline_at - datetime.now(UTC)).total_seconds())

    def expired(self) -> bool:
        return self.remaining() <= 0

    def timeout(self, *, minimum: float = 0.001) -> float:
        return max(minimum, self.remaining())

    def check(self) -> None:
        if self.expired():
            raise timeout_error("Execution deadline exceeded")


class CancellationHandle:
    """Execution-scoped cooperative cancellation signal."""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            from dw_sdk.errors.base import cancellation_error

            raise cancellation_error()

    async def wait(self) -> None:
        await self._event.wait()


class ConcurrencyLimiter:
    """Global and optional per-Graph bounded concurrency."""

    def __init__(
        self,
        global_limit: int,
        per_graph_limits: dict[str, int] | None = None,
    ) -> None:
        if global_limit < 1:
            raise ValueError("global_limit must be >= 1")
        self._global = asyncio.Semaphore(global_limit)
        self._per_graph = {
            graph_id: asyncio.Semaphore(limit)
            for graph_id, limit in (per_graph_limits or {}).items()
        }
        self._active = 0
        self._peak = 0
        self._lock = asyncio.Lock()

    @property
    def active(self) -> int:
        return self._active

    @property
    def peak(self) -> int:
        return self._peak

    async def _track_enter(self) -> None:
        async with self._lock:
            self._active += 1
            self._peak = max(self._peak, self._active)

    async def _track_exit(self) -> None:
        async with self._lock:
            self._active = max(0, self._active - 1)

    @contextlib.asynccontextmanager
    async def acquire(self, graph_id: str, *, timeout: float | None = None) -> AsyncIterator[None]:
        per_graph = self._per_graph.get(graph_id)
        try:
            if timeout is None:
                await self._global.acquire()
                if per_graph is not None:
                    await per_graph.acquire()
            else:
                await asyncio.wait_for(self._global.acquire(), timeout=timeout)
                if per_graph is not None:
                    try:
                        await asyncio.wait_for(per_graph.acquire(), timeout=timeout)
                    except BaseException:
                        self._global.release()
                        raise
        except TimeoutError as exc:
            raise concurrency_error(
                "Execution concurrency limit reached", graph_id=graph_id
            ) from exc
        await self._track_enter()
        try:
            yield
        finally:
            await self._track_exit()
            if per_graph is not None:
                per_graph.release()
            self._global.release()


class GracefulStop:
    """Stops acquisition loops and lets active work drain."""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def request(self) -> None:
        self._event.set()

    @property
    def stopping(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()

    async def sleep(self, seconds: float) -> bool:
        """Sleep unless stop is requested. Returns True if stop was requested."""

        if self.stopping:
            return True
        try:
            await asyncio.wait_for(self._event.wait(), timeout=seconds)
            return True
        except TimeoutError:
            return False


class BoundedExecutor:
    """Isolate blocking synchronous work from the event loop."""

    def __init__(self, max_workers: int = 8, *, queue_limit: int = 64) -> None:
        from concurrent.futures import ThreadPoolExecutor

        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="dw-blocking")
        self._slots = asyncio.Semaphore(queue_limit)

    async def run(self, func, *args, timeout: float | None = None, **kwargs):
        async with self._slots:
            future = self._executor.submit(func, *args, **kwargs)
            try:
                return await asyncio.wait_for(
                    asyncio.wrap_future(future), timeout=timeout
                )
            except TimeoutError as exc:
                raise timeout_error("Blocking operation deadline exceeded") from exc

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def utcnow() -> datetime:
    return datetime.now(UTC)
