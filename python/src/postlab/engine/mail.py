"""What Macs that train one run together send each other: numbers between layers, and gradients.

The gateway says who does what, and only it knows if something went wrong elsewhere. So whoever
waits for mail here waits until it comes, or until the gateway calls the work off.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import sys
import time
from collections.abc import Callable, Collection, Coroutine
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import numpy as np
import torch
from torch import Tensor

from postlab import _types as types
from postlab.engine.errors import APIError

PIECE = 8 * 2**20  # of something big
RATE_FROM = 256 * 1024  # with less, it's mostly the wait for the answer
MOST_BYTES = 512 * 2**20  # that nobody here has asked for yet
REACH = "reach"  # the name of mail that's only sent to see how fast it is
TRY_BYTES = 2**20
# Longer than the gateway waits for a Mac that's gone (``SAME_MAC_S``). So then both are there, and
# only the way between them isn't.
CUT_OFF_S = 150.0
SLOW_S = 5.0  # worth a line in the log
WAITS = (0.05, 0.2, 0.5, 1.0)  # between tries, the last one again and again
_COUNT = 4  # bytes that say in how many pieces something comes
_AS = {torch.bfloat16: torch.int16}  # NumPy doesn't know it: the same bits by another name


def packed(tensor: Tensor) -> bytes:
    kind, tensor = tensor.dtype, tensor.detach().cpu().contiguous()
    data = tensor.view(_AS.get(kind, kind)).numpy().tobytes()
    about = {"kind": str(kind).removeprefix("torch."), "shape": list(tensor.shape)}
    return json.dumps(about).encode() + b"\n" + data


def unpacked(mail: bytes) -> Tensor:
    try:
        about, _, data = mail.partition(b"\n")
        about = json.loads(about)
        kind = {"float16": torch.float16, "bfloat16": torch.bfloat16, "float32": torch.float32}[
            about["kind"]
        ]
        plain = torch.frombuffer(bytearray(data), dtype=_AS.get(kind, kind))
        return plain.view(about["shape"]).view(kind)
    except (ValueError, KeyError, TypeError, RuntimeError):
        raise APIError(422, "invalid_request", "This mail can't be read.") from None


class NoWay(Exception):
    """To another Mac there's no direct way, only through a relay."""


NO_WAY = (httpx.HTTPError, ConnectionError, NoWay)


class CalledOff(APIError):
    """The gateway starts over, or the run is gone from here."""

    def __init__(self) -> None:
        super().__init__(409, "called_off", "This work was called off.")


@dataclass
class Mailbox:
    """By name: each piece of mail is sent for one purpose, and taken once."""

    _here: dict[str, bytes] = field(default_factory=dict)
    _taken: set[str] = field(default_factory=set)  # it may come twice, if the answer got lost
    _wanted: dict[str, asyncio.Future[bytes]] = field(default_factory=dict)

    def put(self, name: str, data: bytes) -> None:
        if name in self._taken or name in self._here:
            return
        if (wanted := self._wanted.pop(name, None)) is not None and not wanted.done():
            self._taken.add(name)
            wanted.set_result(data)
            return
        if sum(map(len, self._here.values())) + len(data) > MOST_BYTES:
            raise APIError(503, "mailbox_full", "Too much is waiting here already.")
        self._here[name] = data

    async def get(self, name: str) -> bytes:
        if name in self._here:
            self._taken.add(name)
            return self._here.pop(name)
        self._wanted[name] = asyncio.get_running_loop().create_future()
        return await self._wanted[name]

    async def get_whole(self, name: str) -> bytes:
        """What ``Post.send_whole`` sent."""
        first = await self.get(f"{name}-0")
        count = int.from_bytes(first[:_COUNT], "big")
        rest = [await self.get(f"{name}-{i}") for i in range(1, count)]
        return b"".join([memoryview(first)[_COUNT:], *rest])

    def forget(self) -> None:
        """What was sent for work that's done or called off."""
        for wanted in self._wanted.values():
            if not wanted.done():
                wanted.set_exception(CalledOff())
        self._here.clear(), self._taken.clear(), self._wanted.clear()


class Ways(Protocol):
    """How this Mac reaches the others: ``postlab.tunnel.ways``."""

    async def url(self, to: types.Member) -> str: ...
    def addresses(self) -> list[str]: ...
    def keep(self, macs: Collection[str]) -> object: ...
    def about(self, to: types.Member) -> str: ...


class Post:
    """Sends mail to the other Macs of a run."""

    def __init__(self, ways: Ways | None = None):
        """Without ``ways``, for tests, a Mac is where its ``url`` says. With them that's never
        looked at: somebody else wrote it, and it could be anything on this Mac's network."""
        self._ways = ways
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
        self.sent: list[tuple[int, float]] = []  # bytes and seconds

    async def close(self) -> None:
        await self._http.aclose()

    def rate(self) -> float | None:
        """Bytes a second on the way to the others, as far as anything big was sent."""
        big = [(size, s) for size, s in self.sent if size >= RATE_FROM]
        return sum(size for size, _ in big) / max(sum(s for _, s in big), 1e-6) if big else None

    async def send_whole(self, to: types.Member, name: str, data: bytes) -> None:
        """Of any size. It goes in pieces, all on their way at once."""
        pieces = [data[at : at + PIECE] for at in range(0, len(data), PIECE)] or [b""]
        pieces[0] = len(pieces).to_bytes(_COUNT, "big") + pieces[0]
        await together(*(self.send(to, f"{name}-{i}", p) for i, p in enumerate(pieces)))

    async def _url(self, to: types.Member) -> str:
        return to.url if self._ways is None else await self._ways.url(to)

    async def _put(self, to: types.Member, name: str, data: bytes) -> httpx.Response:
        return await self._http.put(
            f"{await self._url(to)}/v1/sessions/{to.session_id}/mail/{name}",
            content=data,
            headers={"Authorization": f"Bearer {to.key}"} if to.key else {},
        )

    async def reach(self, to: types.Member) -> float | None:
        """Bytes a second on the way there. None: there's no direct one."""
        try:
            (await self._put(to, REACH, b"")).raise_for_status()
            began = time.monotonic()
            (await self._put(to, REACH, bytes(TRY_BYTES))).raise_for_status()
        except NO_WAY:
            return None
        return TRY_BYTES / max(time.monotonic() - began, 1e-4)

    async def send(self, to: types.Member, name: str, data: bytes) -> None:
        """Tried until it's there. The gateway notices a Mac that's gone, and calls this off."""
        waits, first_try = itertools.chain(WAITS, itertools.repeat(WAITS[-1])), time.monotonic()
        while True:
            began = time.monotonic()
            try:
                r = await self._put(to, name, data)
                went = f"answered {r.status_code}"
                if r.status_code < 400:
                    took = time.monotonic() - began
                    self.sent.append((len(data), took))
                    if took > SLOW_S:
                        self._note(to, name, data, took, "was slow")
                    return
                if r.status_code < 500:
                    raise APIError(409, "not_taken", f"Another Mac didn't take the work: {r.text}")
            except NO_WAY as e:  # there was a way, so there may be again
                went = type(e).__name__
            self._note(to, name, data, time.monotonic() - began, went)
            if time.monotonic() - first_try > CUT_OFF_S:
                raise APIError(409, "no_way", "Two Macs can't reach each other directly any more.")
            await asyncio.sleep(next(waits))

    def _note(self, to: types.Member, name: str, data: bytes, took: float, went: str) -> None:
        """In the engine's log: why a run stood still can't be seen anywhere else."""
        way = self._ways.about(to) if self._ways is not None else ""
        said = f"mail {name}, {len(data)} bytes, {took:.1f} s: {went}. {way}"
        print(time.strftime("%H:%M:%S"), said, file=sys.stderr, flush=True)


async def together(*work: Coroutine[Any, Any, Any]) -> list[Any]:
    """All at once. The first error ends the others too, and is raised as it is."""
    tasks = [asyncio.create_task(one) for one in work]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()


async def add_up(
    mine: np.ndarray,
    ring: list[types.Member],
    place: int,
    name: str,
    mailbox: Mailbox,
    post: Post,
) -> None:
    """Every Mac's numbers, added to ``mine`` in place. All of them end with the same bits.

    The numbers are cut into as many parts as there are Macs. Each Mac passes a part to the next
    one, which adds its own, until each part has been everywhere. Then the sums go round once more.
    """
    n, after = len(ring), ring[(place + 1) % len(ring)]
    ends = [len(mine) * i // n for i in range(n + 1)]

    def part(i: int) -> np.ndarray:
        return mine[ends[i % n] : ends[i % n + 1]]

    async def give(step: int, numbers: np.ndarray) -> None:
        data = memoryview(numbers).cast("B")
        for at in range(0, max(len(data), 1), PIECE):
            await post.send(after, f"{name}-{step}-{at}", bytes(data[at : at + PIECE]))

    async def take(step: int, numbers: np.ndarray, use: Callable) -> None:
        data = memoryview(numbers).cast("B")
        for at in range(0, max(len(data), 1), PIECE):
            came = np.frombuffer(await mailbox.get(f"{name}-{step}-{at}"), mine.dtype)
            here = numbers[at // mine.itemsize : (at + PIECE) // mine.itemsize]
            if came.shape != here.shape:
                raise APIError(422, "invalid_request", "The Macs have different layers.")
            await asyncio.to_thread(use, here, came)

    def add(here: np.ndarray, came: np.ndarray) -> None:
        here += came

    for step in range(2 * (n - 1)):
        out, back = part(place - step), part(place - step - 1)
        if step >= n - 1:
            out, back = part(place + 1 - (step - n + 1)), part(place - (step - n + 1))
        # What's sent must not change under way: these are two different parts.
        await together(give(step, out), take(step, back, np.copyto if step >= n - 1 else add))
