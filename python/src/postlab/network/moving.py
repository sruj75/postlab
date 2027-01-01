"""What a run needs to go on at another Mac (SPEC-movable-runs): a copy of its state, made while the
training goes on, and every call since. Saved states come to this Mac the same way."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import sys
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from postlab import _types as types
from postlab import models, progress
from postlab._client import APIError
from postlab._refused import Refused, in_short
from postlab.network.keep import Keep
from postlab.network.place import LORA_ALPHA, Place, TooSlow, adapter_of
from postlab.network.team import Team, is_team

if TYPE_CHECKING:
    from postlab.network.computer import Computer

LIVE_WEIGHTS = 8  # saved without a name, to sample from: each is a file on the Mac
COPY_EVERY_S = 10 * 60.0
SLOW_FOR_S = 30 * 60.0  # then a copy is tried again
KEEP_FREE = 5 * 2**30  # with less on this Mac's disk, no more copies
TOO_OLD = (
    f"This sampling client is too old. Of those made without a name, the newest {LIVE_WEIGHTS} "
    "work. Use save_weights_for_sampler(name) to keep one."
)
GONE_WITH_ITS_MAC = (
    "These weights were only on a Mac that left. Make a new sampling client from the training one."
)
KEPT = "Saved states are kept for 24 hours."


class Saved(Protocol):
    """A saved state of a run."""

    kind: str
    name: str
    path: str  # as scripts write it
    on: dict[str, str]  # Macs that have it: the engine's own path
    here: Path | None  # on this Mac, whole
    folder: Path  # where it comes to
    coming: asyncio.Task | None  # what brings the states of its run


class Sampler(Protocol):
    """Who asks for answers, and with which weights."""

    saved: Saved | None  # None: untrained
    newest: bool  # always the weights that the run saved last
    now: Sampler  # whose weights an answer that begins now is written with
    gone: str | None  # why it no longer works


class Moving:
    def __init__(self, computer: Computer) -> None:
        self.computer = computer
        self.origin: tuple[Saved, bool] | None = None  # what it began with, and Adam's memory?
        self.calls: Keep | None = None
        self.copied_at = time.monotonic()
        self.copy: tuple[int, dict[str, str], Team] | None = None  # made there, and not here yet
        self.bringing: asyncio.Task | None = None
        self.live: deque[Sampler] = deque()
        self._slow_until = 0.0
        self._unstepped = False  # gradients that no step has used yet
        self._coming: dict[Sampler, asyncio.Task[Path]] = {}  # weights, on their way to this Mac

    def start(self, folder: Path, origin: tuple[Saved, bool] | None) -> None:
        self.calls, self.origin, self.copied_at = Keep(folder), origin, time.monotonic()

    def close(self) -> None:
        self.calls.close()

    # The calls since the copy

    def did(self, kind: str, body: bytes) -> None:
        self.calls.add(kind, body)
        if kind != "save":
            self._unstepped = kind == "train"

    async def begin(self, team: Team) -> None:
        """A session there, with what the run had at its last copy, or began with."""
        user = self.computer.user
        if self.calls.copy is not None:
            await self._from_here(team, self.calls.copy, True)
        elif self.origin is not None:
            await self._from_saved(team, *self.origin)
        else:
            file = models.file_for(user.base_model)
            await team.create(
                types.CreateSessionRequest(base_model=file, lora_alpha=LORA_ALPHA, **user.lora)
            )

    async def do_again(self, team: Team) -> int:
        """Every call since that moment. Returns how many steps were among them."""
        steps = 0
        for kind, body in self.calls.since():
            if self.computer.ended:
                raise Refused(self.computer.ended)
            if kind == "train":
                ask = types.ForwardBackwardRequest.model_validate_json(body)
                await team.batch(ask, forward_only=False)
            elif kind == "step":
                await team.optim_step(types.AdamParams.model_validate_json(body))
                steps += 1
            else:
                b = json.loads(body)
                on = await team.save(b["kind"], b["name"])
                for one in (*self.computer.user.states, *(s.saved for s in self.live)):
                    if (one.kind, one.name) == (b["kind"], b["name"]):
                        one.on |= on
        lost = [s for s in self.live if not team.has(s.saved.on) and s.saved.here is None]
        for sampler in lost:
            sampler.gone = GONE_WITH_ITS_MAC
            self.live.remove(sampler)
        return steps

    # States, and where they are

    def only_on(self) -> str | None:
        """The one Mac that has what the run begins with."""
        if self.origin is None or self.calls.copy is not None or self.origin[0].here is not None:
            return None
        return next((mac for mac in reversed(self.origin[0].on) if not is_team(mac)), None)

    async def _from_here(self, team: Team, state: Path, with_optimizer: bool) -> None:
        brought = await team.send_state(state)
        await team.from_state(brought, with_optimizer)
        await team.forget(brought)

    async def _from_saved(self, team: Team, saved: Saved, with_optimizer: bool) -> None:
        if team.hands[0].layers is not None:
            await self._from_here(team, await self._state_here(saved), with_optimizer)
            return
        place = team.hands[0].place
        while True:
            path = await self.path_of(saved, place)
            try:
                return await team.from_state({place.id: path}, with_optimizer)
            except APIError as e:
                if e.code not in ("checkpoint_not_found", "session_not_found"):
                    raise
                del saved.on[place.id]  # and now from here, if it's here

    async def path_of(self, saved: Saved, place: Place) -> str:
        """The engine's path there. A state it doesn't have is brought."""
        async with place.bringing:
            if place.id not in saved.on:
                saved.on[place.id] = await place.send_state(await self._state_here(saved))
            return saved.on[place.id]

    @staticmethod
    async def _state_here(saved: Saved) -> Path:
        """On this Mac, if need be once it has come."""
        coming = saved.coming
        if saved.here is None and coming is not None:
            await asyncio.wait([coming])
        if saved.here is None:
            raise Refused(f"No Mac has {saved.path} any more. {KEPT}")
        return saved.here

    def make_room(self, saved: Saved) -> None:
        """For weights without a name. Only the newest few stay on the Mac."""
        if len(self.live) == LIVE_WEIGHTS:
            self._drop_oldest()
        taken = {s.saved.name for s in self.live}
        names = (f"postlab-live-{i}" for i in range(LIVE_WEIGHTS))
        saved.name = next(name for name in names if name not in taken)

    def _drop_oldest(self) -> None:
        # The newest may still be asked, however old it is.
        oldest = next(s for s in self.live if not (s.newest and s.now is s))
        self.live.remove(oldest)
        oldest.gone = TOO_OLD
        if (task := self._coming.pop(oldest, None)) is not None:
            task.cancel()
        if (here := oldest.saved.here) is not None:
            oldest.saved.here = None
            shutil.rmtree(here, ignore_errors=True)

    async def weights_here(self, sampler: Sampler) -> Path:
        """On this Mac, to hand on to others. Brought once, however many want them."""
        if sampler.gone:
            raise Refused(sampler.gone)
        if sampler.saved.here is not None:
            return sampler.saved.here
        if (task := self._coming.get(sampler)) is None or (task.done() and task.exception()):
            task = self._coming[sampler] = asyncio.create_task(self._to_here(sampler.saved))
        return await asyncio.shield(task)

    async def _to_here(self, saved: Saved) -> Path:
        team = self.computer.there()
        if not team.has(saved.on):
            raise Refused(f"{team.name} doesn't have these weights.")
        folder = self.calls.folder / f"{saved.name}-{len(self._coming)}"
        try:
            await team.fetch_state(saved.on, folder)
        except (APIError, TooSlow) as e:
            raise Refused(f"The weights couldn't be brought here: {e}") from e
        if any(s.saved is saved for s in self.live):  # a named one comes here by itself
            saved.here = folder
        return folder

    # Copies, while the training goes on

    async def copy_now(self) -> None:
        """Only right after a step: a state leaves out gradients that no step has used."""
        now = time.monotonic()
        if self._unstepped or self.copy is not None or now < self._slow_until:
            return
        if shutil.disk_usage(self.calls.folder).free < KEEP_FREE:
            return
        self.copied_at, team = now, self.computer.team
        with contextlib.suppress(APIError):  # the next call says why
            on = await team.save("weights", "postlab-copy")
            self.copy = self.calls.mark(), on, team
            self.bring_soon()

    async def copy_if_due(self) -> None:
        if time.monotonic() - self.copied_at >= COPY_EVERY_S:
            await self.copy_now()

    async def keep_all(self) -> None:
        """What the run did on its Mac comes here, before it leaves it."""
        if any(self.calls.since()):
            await self.copy_now()
            if self.bringing is not None:
                await asyncio.wait([self.bringing])

    def bring_soon(self) -> None:
        if self.bringing is None or self.bringing.done():
            self.bringing = asyncio.create_task(self._bring_all())

    async def bring_the_rest(self) -> None:
        """After the run. The Mac keeps its states for a day, and has its next job."""
        try:
            if self.bringing is not None:
                await asyncio.wait([self.bringing])
            self.bring_soon()
            await self.bringing
        finally:
            self.bringing.cancel()

    async def _bring_all(self) -> None:
        """Saved states first: once a copy is here, no call from before it is done again, so what
        that saved must be here too."""
        c = self.computer
        while (team := c.team) is not None:
            saved = next((s for s in c.user.states if not s.here and team.has(s.on)), None)
            if c.ended and (saved is None or saved.kind != "weights"):
                break  # the newest to sample from came as the result
            if self.copy is not None and self.copy[2] is not team:
                self.copy = None  # it moved since
            if saved is None and self.copy is None:
                break
            try:
                if time.monotonic() < self._slow_until:
                    self.copy = None
                    break
                if saved is not None:
                    await self._bring_saved(saved, team)
                else:
                    await self._bring_copy()
            except TooSlow:
                self._slow_until = time.monotonic() + SLOW_FOR_S
                if not c.ended:
                    c.user.tell(progress.CantMove(step=c.user.step))
            except APIError as e:
                if saved is not None and e.code == "checkpoint_not_found":
                    team.drop(saved.on)
                    continue
                self._not_brought(e)
                break
            except (OSError, ValueError) as e:
                self._not_brought(e)
                break

    def _not_brought(self, e: Exception) -> None:
        """Without it the run would start further back, that's all. There's a next time."""
        self.copy = None
        print(f"not brought: {in_short(e)}", file=sys.stderr, flush=True)

    async def _bring_saved(self, saved: Saved, team: Team) -> None:
        states, folder = self.computer.user, saved.folder
        await team.fetch_state(saved.on, folder)
        if any(s is saved for s in states.states):  # else a newer one has its name, and comes next
            saved.here = folder
            states.came(saved)
        elif not any(s.path == saved.path for s in states.states):  # it was deleted meanwhile
            shutil.rmtree(folder, ignore_errors=True)

    async def _bring_copy(self) -> None:
        mark, on, team = self.copy
        folder = self.calls.folder / f"copy-{mark}"
        try:
            if not team.has(on):
                return
            await team.fetch_state(on, folder)
            c = self.computer
            if team is c.team and not c.ended:  # else it's of no use any more
                self.calls.copied(mark, folder)
        finally:
            self.copy = None

    # For other programs

    async def result(self, saved: Saved, folder: Path) -> tuple[progress.Adapter, str | None]:
        """These weights, as an adapter in the run's folder. And their path on the run's Mac."""
        team, add = self.computer.team, self.computer.user.tell
        on = saved.on.get(team.hands[0].id) if team is not None else None
        if saved.here is not None:
            return await asyncio.to_thread(adapter_of, saved.here, folder), on
        if team is None or not team.has(saved.on):
            raise OSError("The Mac that had it is gone.")
        return await team.bring(saved.on, folder, add), on
