"""Which Macs there are, and which of them a run gets: one, several together, or one more to help
(SPEC-connections, SPEC-planner)."""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, TypeVar

from postlab import models, progress
from postlab._refused import Refused
from postlab.network.pick import (
    PASSES,
    REFUSALS,
    Cant,
    Listed,
    Macs,
    Need,
    best,
    cant,
    join_s,
    to_help,
    why_not,
)
from postlab.network.place import Facts, Place
from postlab.network.plan import Plan
from postlab.network.sharing import Candidate, NotAll, could_hold, split
from postlab.network.speeds import Speeds
from postlab.network.team import Hand

T = TypeVar("T")
# How long a run waits for the first Macs to be heard from, when PostLab has only just started.
CONNECT_WITHIN_S = 20.0
FREE_WITHIN_S = 3.0  # and for a Mac to say that our last run there is over
AFTER_A_NO_S = 1.0, 6.0  # between two looks, after one of several said no: some moment in between


class NoMacNow(Refused):
    """None that can take the run, but one may later."""

    reason: Literal["no_mac", "own_mac"] = "no_mac"
    wait_s: float | None = None  # until the next look. None: as always


class SomebodyWasFaster(NoMacNow):
    """Of the Macs that the run needs at once, one was taken a moment before. Whoever took it may
    want the others too, so they don't ask again at the same time."""

    @property
    def wait_s(self) -> float:
        return random.uniform(*AFTER_A_NO_S)


class NeedsOwnMac(NoMacNow):
    """With the user's own Mac it could begin. They're asked first."""

    reason = "own_mac"


class Network:
    def __init__(self, speeds: Path) -> None:
        self.speeds = Speeds(speeds)
        self.macs = Macs()
        self._changed = asyncio.Event()
        self._quitting = False

    def hear(self, macs: Macs) -> None:
        """What the app says: all Macs there are now."""
        self.macs = macs
        self._wake()

    def quit(self) -> None:
        self._quitting = True
        self._wake()

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def _heard(self, find: Callable[[], T]) -> T:
        """Looks again for a while if a Mac may still say that it's free."""
        began = time.monotonic()
        while True:
            if self._quitting:
                raise Refused("PostLab was quit.")
            try:
                return find()
            except Refused:
                ours = [m for m in self.macs.macs if m.says and m.says.yours and not m.holds_ours]
                wait_s = CONNECT_WITHIN_S if self.macs.new else 0.0
                if any(mac.says.busy for mac in ours):
                    wait_s = max(wait_s, FREE_WITHIN_S)
                left_s = began + wait_s - time.monotonic()
                if left_s <= 0:
                    raise
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(left_s):
                    await self._changed.wait()

    async def find(self, need: Need, only: str | None, said_no: dict[str, str]) -> list[Hand]:
        """A Mac for the run, or several with some layers each. ``only``: the one that has the saved
        state. ``said_no``: Macs that were asked already, and the code of what each answered."""
        if only is not None:
            return [Hand(await self._heard(lambda: self._this_one(only)))]
        try:
            return [Hand(await self._heard(lambda: self._one(need, said_no)))]
        except Refused as e:
            if self._quitting:
                raise
            return await self._together(need, str(e))

    def _this_one(self, mac: str) -> Place:
        """Whatever it's doing: it says itself if it's busy."""
        found = next((m for m in self.macs.macs if m.id == mac), None)
        if found is None:
            raise Refused("The Mac that has this saved state isn't in PostLab any more.")
        if found.says is None or found.url is None:
            raise Refused(f"This saved state is on {found.name}, which is offline.")
        return Place(found.url, found.key, found.name, found.id)

    def _one(self, need: Need, said_no: dict[str, str]) -> Place:
        need.version = self.macs.version
        left = [mac for mac in self.macs.macs if mac.id not in said_no]
        while (mac := best(left, need, self.speeds)) is not None:
            if mac.url is not None:
                return self._place(mac, need)
            left.remove(mac)  # its link has just gone
        names = {mac.id: mac for mac in self.macs.macs}
        why = [
            why_not(names[mac], REFUSALS.get(code, Cant.OFFLINE))
            for mac, code in said_no.items()
            if mac in names
        ]
        reasons = [(mac, cant(mac, need)) for mac in left]
        why += [why_not(mac, no) for mac, no in reasons if no not in (None, Cant.THIS_MAC)]
        if not why:
            raise Refused("No other Mac is online.")
        raise Refused(f"No Mac could take this job. {'. '.join(why)}.")

    def _place(self, mac: Listed, need: Need) -> Place:
        """With what the plan has to know of it."""
        facts = Facts(
            room_gb=mac.says.room,
            speed=self.speeds.of(mac.id, need.base_model),
            link=self.speeds.link(mac.id),
            join_s=join_s(mac, need.base_model),
            stays=mac.says.stays,
            helped=mac.says.helped_h,
        )
        return Place(mac.url, mac.key, mac.name, mac.id, facts)

    async def _together(self, need: Need, why: str) -> list[Hand]:
        """The model fits none of them, or not now, but maybe all together. The user's own Mac only
        takes part if it doesn't work without, and never without asking them."""
        need.version = self.macs.version
        reasons = [cant(mac, need) for mac in self.macs.macs]
        wait = any(no is None or no in PASSES for no in reasons)  # one may get free
        # A model that would fit a busy one waits for it. But one whose owner's apps need the memory
        # may never have it free.
        soon = any(no is None or no in PASSES - {Cant.TOO_FULL} for no in reasons)
        macs = [] if soon else [m for m in self.macs.macs if m.url is not None]
        parts = [(mac, cant(mac, need, part=True)) for mac in macs]
        macs = [mac for mac, no in parts if no is None or no in PASSES]
        free = [mac for mac, no in parts if no is None]

        def none(more: str = "") -> Refused:
            instead = models.instead_of(need.base_model, max(self._rooms_gb(), default=0.0))
            return NoMacNow(why) if wait else Refused(why + more + instead)

        if not macs:
            raise none()

        def whole(macs: list[Listed], own_gb: float = 0.0) -> Plan:
            rooms = [mac.says.room for mac in macs] + ([own_gb] if own_gb else [])
            return could_hold(need.base_model, need.rank, rooms)

        own, own_may, own_gb = self.macs.own, need.run in self.macs.own_for, 0.0
        if own is not None and (own_may or not wait) and not whole(macs).holds:
            if whole(macs, own.room_gb).holds and not own_may:
                raise NeedsOwnMac(
                    f"{why} Together with your own Mac they have room for it. "
                    "It will be slow to use meanwhile."
                )
            own_gb = own.room_gb
        own_free = own_gb if own is not None and own.free else 0.0
        plan = whole(macs, own_gb)
        if plan.holds and not whole(free, own_free).holds:
            raise NoMacNow(f"{why} It takes several Macs together, and some are busy.")
        if not plan.holds:
            raise none(f" {plan.why}")
        places = [self._place(mac, need) for mac in free]
        if own_free:
            places.append(Place(own.url, own.key, "This Mac", own.id, Facts(room_gb=own_gb)))
        try:
            hands = await split(need.base_model, need.rank, [Candidate(p) for p in places])
        except NotAll as e:
            raise SomebodyWasFaster(str(e)) from None
        if not hands:
            raise none(f" {plan.why}")
        return hands

    def helper(self, need: Need, part: bool) -> Place | None:
        """An idle Mac that can help with the run, the fastest first."""
        need.version = self.macs.version
        left = list(self.macs.macs)
        while (mac := to_help(left, need, self.speeds, part)) is not None:
            if mac.url is not None:
                return self._place(mac, need)
            left.remove(mac)
        return None

    def saw(
        self, base_model: str, mac: str, step: progress.Step, trained: progress.Trained | None
    ) -> None:
        """How fast its Macs were, for choosing the next time. ``mac``: the run's first."""
        if trained is None or not trained.macs:
            return self.speeds.saw(mac, base_model, step.tokens, step.mac_s or 0.0)
        for one in trained.macs:
            self.speeds.saw(one.id, base_model, trained.tokens * one.share, one.seconds or 0.0)
            self.speeds.saw_link(one.id, one.bytes_per_s or 0.0)

    def _rooms_gb(self) -> list[float]:
        return [m.says.max_model_gb for m in self.macs.macs if m.says and not m.this_mac]

    async def rooms_gb(self) -> list[float]:
        """The biggest model that each Mac online now takes, even if it's busy."""

        def rooms() -> list[float]:
            if not (found := self._rooms_gb()):
                raise Refused("No other Mac is online.")
            return found

        try:
            return await self._heard(rooms)
        except Refused:
            return []
