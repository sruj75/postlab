"""A place to compute: one engine on some Mac, behind a localhost address (SPEC-gateway).

The same rules as ``postlab._client``, without blocking: network errors and 5xx are tried again
for a minute with one Idempotency-Key, so nothing counts twice.
"""

from __future__ import annotations

import asyncio
import itertools
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from postlab import _types as types
from postlab import _weights as weights
from postlab import progress
from postlab._client import (
    _FINAL_5XX,
    _TIMEOUT,
    RETRY_BACKOFF_S,
    RETRY_BUDGET_S,
    APIError,
    ServiceClient,
)

M = TypeVar("M", bound=BaseModel)


class Place:
    def __init__(self, url: str, key: str, name: str = "a Mac", id: str = ""):
        self.url, self.key, self.name, self.id = url, key, name, id
        self.worked: float | None = None  # seconds it computed. None: its PostLab is too old to say
        # The Mac does one thing at a time. A script may ask 2,000 questions at once: these few
        # wait there, the rest here, so a training step gets its turn between them.
        self._samples = asyncio.Semaphore(4)
        self._http = httpx.AsyncClient(
            base_url=url, headers={"Authorization": f"Bearer {key}"}, timeout=_TIMEOUT
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _send(self, method: str, path: str, response: type[M], body: Any, **kw: Any) -> M:
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        if body is not None:
            kw["content"] = body.model_dump_json()
            headers["Content-Type"] = "application/json"
        waits = itertools.chain(RETRY_BACKOFF_S, itertools.repeat(RETRY_BACKOFF_S[-1]))
        deadline = None
        while True:
            try:
                r = await self._http.request(method, path, headers=headers, **kw)
            except httpx.TransportError as e:
                why = f"{self.name} can't be reached ({type(e).__name__})."
                error = APIError(503, "unavailable", why)
            else:
                if (ms := r.headers.get(types.COMPUTE_MS)) is not None:
                    self.worked = (self.worked or 0.0) + float(ms) / 1000
                if r.status_code < 400:
                    return response.model_validate_json(r.content)
                error = _error(r)
                if r.status_code < 500 or r.status_code == 507 or error.code in _FINAL_5XX:
                    raise error
            # A step can be slow, so the minute starts at the first failure.
            deadline = deadline or time.monotonic() + RETRY_BUDGET_S
            left = deadline - time.monotonic()
            if left <= 0:
                raise error
            await asyncio.sleep(min(next(waits), left))

    async def create(self, req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        return await self._send("POST", "/v1/sessions", types.CreateSessionResponse, req)

    async def from_state(self, path: str, with_optimizer: bool) -> types.CreateSessionResponse:
        body = types.FromStateRequest(path=path, with_optimizer=with_optimizer)
        return await self._send(
            "POST", "/v1/sessions/from_state", types.CreateSessionResponse, body
        )

    async def forward_backward(
        self, session_id: str, data: list[types.Datum], forward_only: bool
    ) -> types.ForwardBackwardOutput:
        op = "forward" if forward_only else "forward_backward"
        body = types.ForwardBackwardRequest(data=data, loss_fn="cross_entropy")
        path = f"/v1/sessions/{session_id}/{op}"
        return await self._send("POST", path, types.ForwardBackwardOutput, body)

    async def optim_step(
        self, session_id: str, params: types.AdamParams
    ) -> types.OptimStepResponse:
        body = types.OptimStepRequest(adam_params=params)
        path = f"/v1/sessions/{session_id}/optim_step"
        return await self._send("POST", path, types.OptimStepResponse, body)

    async def save(self, session_id: str, kind: str, name: str) -> str:
        op = "save_state" if kind == "weights" else "save_weights_for_sampler"
        path = f"/v1/sessions/{session_id}/{op}"
        body = types.SaveRequest(name=name)
        return (await self._send("POST", path, types.SaveWeightsResponse, body)).path

    async def sample(self, req: types.SampleRequest) -> types.SampleResponse:
        async with self._samples:
            return await self._send("POST", "/v1/sample", types.SampleResponse, req)

    async def info(self) -> types.InfoResponse:
        return await self._send("GET", "/v1/info", types.InfoResponse, None)

    async def bring(self, path: str, folder: Path, add: Callable[[Any], None]) -> progress.Adapter:
        """Downloads an adapter to ``folder/adapter``, and says how far it is once a second."""
        loop, began, last, size = asyncio.get_running_loop(), time.monotonic(), 0.0, 0

        def report(done: int, total: int) -> None:
            nonlocal last, size
            size = total
            if done == total or time.monotonic() - last >= 1.0:
                last = time.monotonic()
                event = progress.Download(done_bytes=done, total_bytes=total)
                loop.call_soon_threadsafe(add, event)

        def work() -> None:
            client = ServiceClient(base_url=self.url, api_key=self.key)
            weights.unpack_adapter(weights.fetch(path, client, report), folder / "adapter")

        await asyncio.to_thread(work)
        took = round(time.monotonic() - began, 1)
        return progress.Adapter(dir=str(folder / "adapter"), bytes=size, seconds=took)

    async def end(self, session_id: str) -> None:
        """Frees the Mac for the next job. The saved states stay on it for 24 hours."""
        path = f"/v1/sessions/{session_id}"
        await self._send(
            "DELETE", path, types.DeleteSessionResponse, None, params={"keep_saved": "true"}
        )


def _error(r: httpx.Response) -> APIError:
    try:
        e = types.ErrorResponse.model_validate_json(r.content).error
    except ValueError:
        return APIError(r.status_code, "http_error", r.text[:500])
    return APIError(r.status_code, e.code, e.message)
