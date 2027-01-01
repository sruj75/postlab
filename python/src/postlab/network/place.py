"""A place to compute: one engine on some Mac, behind a localhost address (SPEC-network).

The same rules as ``postlab._client``, without blocking: network errors and 5xx are tried again
for a minute with one Idempotency-Key, so nothing counts twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import itertools
import os
import shutil
import time
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from postlab import _types as types
from postlab import _weights, progress
from postlab._client import (
    _FINAL_5XX,
    _TIMEOUT,
    RETRY_BACKOFF_S,
    RETRY_BUDGET_S,
    APIError,
    Engine,
)

M = TypeVar("M", bound=BaseModel)
PIECE = 8 * 2**20  # of a state on its way to a Mac
ABOUT = "about.json"
TOO_SLOW_S = 30 * 60.0  # a copy that takes longer isn't worth making
JUDGED_AFTER_S = 10.0
LORA_ALPHA = 32  # Tinker's, at every rank


# The run is gone from that Mac, or the Mac itself is. Its owner may have wanted that, so it isn't
# asked again.
NOT_THERE_AGAIN = {"stopped_by_host", "unauthorized", "not_connected"}
TOO_SMALL = {"insufficient_memory", "gpu_failed"}
# After any of these the run can't go on there.
LOST = {
    "gave_way",
    "no_way",
    "stopped_by_host",
    "not_connected",
    "on_battery",
    "low_battery",
    "not_available",
    "session_not_found",
    "unavailable",
    "unauthorized",
}


class TooSlow(Exception):
    """The connection is too slow for a copy of the run."""


class Facts(BaseModel):
    """What the app knows of a Mac, for the plan (SPEC-network)."""

    room_gb: float | None = None  # for layers
    speed: float | None = None  # tokens a second with this model, in runs before
    link: float | None = None  # bytes a second to other Macs, the same
    join_s: float | None = None  # until all of the model is on it
    stays: float | None = None  # the chance that it's still available in an hour
    helped: float | None = None  # hours that it worked for others, lately


class Place:
    in_a_test = False  # where all Macs are one, and reach each other the way we do

    def __init__(
        self, url: str, key: str, name: str = "a Mac", id: str = "", facts: Facts | None = None
    ):
        self.url, self.key, self.name, self.id = url, key, name, id
        self.facts = facts or Facts()
        self.addresses: list[str] = []  # as other Macs may need them
        self.patience_s = RETRY_BUDGET_S  # how long it's tried when it can't be reached
        self.worked: float | None = None  # seconds it computed. None: its PostLab is too old to say
        self.trained = 0.0  # of that, what wasn't for answers
        self.bringing = asyncio.Lock()  # one state at a time goes there
        self._ticket = ""  # while it's kept for us
        self._keeping: asyncio.Task | None = None
        self._http = httpx.AsyncClient(
            base_url=url, headers={"Authorization": f"Bearer {key}"}, timeout=_TIMEOUT
        )

    async def close(self) -> None:
        await self.let_go()
        await self._http.aclose()

    async def hold(self, ticket: str) -> None:
        """Nobody else gets this Mac until the run has begun there, or this is closed."""
        self._ticket = ticket
        async with asyncio.timeout(types.HOLD_S / 2):
            await self._send("PUT", "/v1/hold", types.Ok, None)
        self._keeping = asyncio.create_task(self._keep())

    async def _keep(self) -> None:
        """What the run has so far may take longer to get there than one yes is good for."""
        while True:
            await asyncio.sleep(types.HOLD_S / 3)
            with contextlib.suppress(APIError):
                await self._send("PUT", "/v1/hold", types.Ok, None)

    def _kept(self) -> None:
        """From here on the engine knows by itself."""
        if self._keeping is not None:
            self._keeping.cancel()
        self._ticket, self._keeping = "", None

    async def let_go(self) -> None:
        if not self._ticket:
            return
        headers = {types.TICKET: self._ticket}
        self._kept()
        with contextlib.suppress(httpx.HTTPError):  # then it runs out
            await self._http.delete("/v1/hold", headers=headers, timeout=2.0)

    async def _send(self, method: str, path: str, response: type[M], body: Any, **kw: Any) -> M:
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        if self._ticket:
            headers[types.TICKET] = self._ticket
        if isinstance(body, BaseModel):
            kw["content"] = body.model_dump_json()
            headers["Content-Type"] = "application/json"
        elif body is not None:
            kw["content"] = body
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
                    if path != "/v1/answers":
                        self.trained += float(ms) / 1000
                if r.status_code < 400:
                    return response.model_validate_json(r.content)
                error = _error(r)
                if r.status_code < 500 or r.status_code == 507 or error.code in _FINAL_5XX:
                    raise error
            # A step can be slow, so the minute starts at the first failure.
            deadline = deadline or time.monotonic() + self.patience_s
            left = deadline - time.monotonic()
            if left <= 0:
                raise error
            await asyncio.sleep(min(next(waits), left))

    async def create(self, req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        made = await self._send("POST", "/v1/sessions", types.CreateSessionResponse, req)
        self._kept()
        return made

    async def from_state(
        self, path: str, with_optimizer: bool, layers: types.Layers | None = None
    ) -> types.CreateSessionResponse:
        body = types.FromStateRequest(path=path, with_optimizer=with_optimizer, layers=layers)
        made = await self._send(
            "POST", "/v1/sessions/from_state", types.CreateSessionResponse, body
        )
        self._kept()
        return made

    async def optim(self, session_id: str, req: types.OptimStepRequest) -> types.OptimStepResponse:
        path = f"/v1/sessions/{session_id}/optim_step"
        return await self._send("POST", path, types.OptimStepResponse, req)

    def member(self, session_id: str) -> types.Member:
        """How another Mac reaches it. That one never gets the key, or the name."""
        found = types.Member(session_id=session_id, mac=self.id, addresses=self.addresses)
        if self.in_a_test:
            found.url, found.key = self.url, self.key
        return found

    async def works_with(self, session_id: str, macs: list[str]) -> None:
        """These may hand over their part of the run from now on."""
        path, body = f"/v1/sessions/{session_id}/team", types.TeamRequest(macs=macs)
        self.addresses = (await self._send("PUT", path, types.TeamResponse, body)).addresses

    async def reach(self, session_id: str, to: list[types.Member]) -> list[float | None]:
        path, body = f"/v1/sessions/{session_id}/reach", types.ReachRequest(to=to)
        return (await self._send("POST", path, types.ReachResponse, body)).bytes_per_s

    async def part(self, session_id: str, ask: types.PartRequest) -> types.PartResponse:
        return await self._send("POST", f"/v1/sessions/{session_id}/part", types.PartResponse, ask)

    async def settle(self, session_id: str, counts: dict[str, bool]) -> None:
        ask = types.SettleRequest(groups=counts)
        await self._send("POST", f"/v1/sessions/{session_id}/settle", types.Ok, ask)

    async def start_over(self, session_id: str) -> None:
        await self._send("POST", f"/v1/sessions/{session_id}/start_over", types.Ok, None)

    async def add_up(self, session_id: str, ask: types.AddUpRequest) -> types.AddUpResponse:
        path = f"/v1/sessions/{session_id}/add_up"
        return await self._send("POST", path, types.AddUpResponse, ask)

    async def copy(self, session_id: str, ask: types.CopyRequest) -> None:
        await self._send("POST", f"/v1/sessions/{session_id}/copy", types.Ok, ask)

    async def save(self, session_id: str, kind: str, name: str) -> str:
        op = "save_state" if kind == "weights" else "save_weights_for_sampler"
        path = f"/v1/sessions/{session_id}/{op}"
        body = types.SaveRequest(name=name)
        return (await self._send("POST", path, types.SaveWeightsResponse, body)).path

    async def answer(self, req: types.AnswersRequest) -> types.AnswersResponse:
        return await self._send("POST", "/v1/answers", types.AnswersResponse, req)

    async def not_needed(self, session_id: str, name: str) -> float | None:
        """Another Mac has written those answers. Returns how fast this one was, in tokens per
        second."""
        path = f"/v1/sessions/{session_id}/answers/{name}"
        return (await self._send("DELETE", path, types.NotNeededResponse, None)).tokens_per_s

    async def stays(self, session_id: str) -> None:
        """This session only helped. From now on it's a run of its own."""
        await self._send("POST", f"/v1/sessions/{session_id}/stays", types.Ok, None)

    async def measure(self) -> float:
        """How fast it is right now, compared to other Macs."""
        return (await self._send("POST", "/v1/measure", types.MeasureResponse, None)).speed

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
            engine = Engine(self.url, self.key)
            archive = engine.get_bytes("/v1/weights/archive", {"path": path}, report)
            _weights.unpack_adapter(archive, folder / "adapter")

        await asyncio.to_thread(work)
        took = round(time.monotonic() - began, 1)
        return progress.Adapter(dir=str(folder / "adapter"), bytes=size, seconds=took)

    async def fetch_state(self, path: str, folder: Path) -> None:
        """A saved state's files into ``folder``, which is only there once all of them are whole.
        A cut connection goes on where it stopped."""
        params = {"path": path}
        about = await self._send("GET", "/v1/states", types.StateAbout, None, params=params)
        coming = folder.with_name(folder.name + ".coming")
        shutil.rmtree(coming, ignore_errors=True)
        coming.mkdir(mode=0o700, parents=True)
        total, done, began = sum(f.bytes for f in about.files.values()), 0, time.monotonic()
        try:
            for name, file in about.files.items():
                with (coming / name).open("wb") as f:
                    async for data in self._bytes({**params, "name": name}, file.bytes):
                        await asyncio.to_thread(f.write, data)
                        done += len(data)
                        took = time.monotonic() - began
                        if took > JUDGED_AFTER_S and took / done * total > TOO_SLOW_S:
                            raise TooSlow
                if await asyncio.to_thread(_digest, coming / name) != file.sha256:
                    raise APIError(502, "not_whole", f"{name} didn't arrive whole.")
            (coming / ABOUT).write_text(about.model_dump_json())
            shutil.rmtree(folder, ignore_errors=True)
            os.replace(coming, folder)
        finally:
            shutil.rmtree(coming, ignore_errors=True)

    async def _bytes(self, params: dict[str, str], size: int) -> AsyncIterator[bytes]:
        at, last = 0, time.monotonic()
        waits = itertools.chain(RETRY_BACKOFF_S, itertools.repeat(RETRY_BACKOFF_S[-1]))
        while at < size:
            headers = {"Range": f"bytes={at}-"}
            try:
                async with self._http.stream(
                    "GET", "/v1/states/file", params=params, headers=headers
                ) as r:
                    if r.status_code >= 400:
                        await r.aread()
                        raise _error(r)
                    async for data in r.aiter_bytes(2**20):
                        at, last = at + len(data), time.monotonic()
                        yield data
            except httpx.TransportError as e:
                if time.monotonic() - last > self.patience_s:
                    why = f"{self.name} can't be reached ({type(e).__name__})."
                    raise APIError(503, "unavailable", why) from None
                await asyncio.sleep(next(waits))

    async def send_state(self, folder: Path) -> str:
        """Brings a state to this Mac. Returns its path there."""
        about = types.StateAbout.model_validate_json((folder / ABOUT).read_text())
        made = await self._send("POST", "/v1/states", types.SaveWeightsResponse, about)
        for name, file in about.files.items():
            with (folder / name).open("rb") as f:
                for at in range(0, file.bytes, PIECE):
                    data = await asyncio.to_thread(f.read, PIECE)
                    where = {"path": made.path, "name": name, "offset": at}
                    await self._send("PUT", "/v1/states/piece", types.Ok, data, params=where)
        done = {"path": made.path}
        await self._send("POST", "/v1/states/done", types.SaveWeightsResponse, None, params=done)
        return made.path

    async def forget_state(self, path: str) -> None:
        """Deletes one saved state of a session that goes on."""
        with contextlib.suppress(APIError):
            await self._send("DELETE", "/v1/states", types.Ok, None, params={"path": path})

    async def forget(self, path: str) -> None:
        """Deletes a state that only came here to go on from, with its folder."""
        session_id = path.removeprefix("postlab://").partition("/")[0]
        with contextlib.suppress(APIError):
            where = f"/v1/sessions/{session_id}"
            await self._send("DELETE", where, types.DeleteSessionResponse, None)

    async def end(self, session_id: str) -> None:
        """Frees the Mac for the next job. The saved states stay on it for 24 hours."""
        path = f"/v1/sessions/{session_id}"
        await self._send(
            "DELETE", path, types.DeleteSessionResponse, None, params={"keep_saved": "true"}
        )


def adapter_of(state: Path, folder: Path) -> progress.Adapter:
    """From a saved state that's here already."""
    began, to = time.monotonic(), folder / "adapter"
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir()
    for name in ("adapter_config.json", "adapter_model.safetensors"):
        shutil.copyfile(state / name, to / name)
    size = sum(f.stat().st_size for f in to.iterdir())
    return progress.Adapter(dir=str(to), bytes=size, seconds=round(time.monotonic() - began, 1))


def _digest(file: Path) -> str:
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _error(r: httpx.Response) -> APIError:
    try:
        e = types.ErrorResponse.model_validate_json(r.content).error
    except ValueError:
        return APIError(r.status_code, "http_error", r.text[:500])
    return APIError(r.status_code, e.code, e.message)
