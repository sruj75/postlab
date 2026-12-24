"""``APIFuture``: Tinker's future type. Blocks on ``.result()``, and works with ``await``."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from typing import Generic, TypeVar

T = TypeVar("T")


class APIFuture(Generic[T]):
    def __init__(self, future: Future[T]):
        self._future = future

    def result(self, timeout: float | None = None) -> T:
        return self._future.result(timeout)

    async def result_async(self) -> T:
        return await asyncio.wrap_future(self._future)

    def done(self) -> bool:
        """PostLab extra: Tinker's APIFuture has no ``done()``."""
        return self._future.done()

    def __await__(self):
        return asyncio.wrap_future(self._future).__await__()
