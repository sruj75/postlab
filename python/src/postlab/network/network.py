"""Which Macs there are, whose turn it is, and which of them a run gets: one, several together, or
one more to help (SPEC-connections, SPEC-planner)."""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Literal, TypeVar

from postlab import models, progress
from postlab._client import APIError
from postlab._refused import Refused
from postlab.network.computer import Computer
from postlab.network.helping import Help
from postlab.network.pick import (
    PASSES,
    REFUSALS,
    SAID_NO,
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
from postlab.network.place import LOST, NOT_THERE_AGAIN, TOO_SMALL, Facts, Place
from postlab.network.plan import Plan
from postlab.network.sharing import Candidate, NotAll, could_hold, split
from postlab.network.speeds import Speeds
from postlab.network.team import Hand, Team

T = TypeVar("T")
# How long a run waits for the first Macs to be heard from, when PostLab has only just started.
CONNECT_WITHIN_S = 20.0
FREE_WITHIN_S = 3.0  # and for a Mac to say that our last run there is over
AFTER_A_NO_S = 1.0, 6.0  # between two looks, after one of several said no: some moment in between
WAIT_S = 2.0  # between two looks for a Mac
WAIT_AT_MOST_S = 24 * 3600.0
QUIET_S = 10.0  # then a run lends its Mac to another one of the same script
SAME_MAC_S = 120.0  # a closed lid or a change of Wi-Fi is usually over by then
LEFT_FOR_S = 31 * 60.0  # by then a Mac has freed itself of a run that left it
FULL = (
    "This Mac's disk was full, so PostLab couldn't keep what the run needs to go on at another Mac."
)
TO_THE_END = "to the end"
LENT = "Its script is using this Mac for another run. It goes on here when it's called again."
NO_LONGER_THERE = (
    "The Mac no longer has this run in its memory. It frees it after 30 minutes without a call, "
    "or when PostLab is restarted there."
)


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
        self.computers: list[Computer] = []  # of all runs that are going
        self._picking = asyncio.Lock()  # one run at a time, so that no two get the same Mac
        self._tasks: set[asyncio.Task] = set()  # most of them: Macs that runs left
        self.gets_help = True  # other Macs may join a run
        self._help: asyncio.Task | None = None

    def hear(self, macs: Macs) -> None:
        """What the app says: all Macs there are now."""
        self.macs = macs
        self._wake()

    def quit(self) -> None:
        self._quitting = True
        self._wake()

    async def close(self) -> None:
        ends = [task for task in self._tasks if task.get_name() == TO_THE_END]
        await asyncio.gather(*ends, return_exceptions=True)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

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

    # Whose turn it is

    def add(self, c: Computer) -> None:
        c.network = self
        self.computers.append(c)
        if self.gets_help and self._help is None:
            self._help = self.soon(Help(self).go_on())

    def remove(self, c: Computer) -> None:
        """Its run is over, and its Macs are free."""
        self.computers.remove(c)
        self.speeds.keep()

    async def settle(self, c: Computer, moves: bool = False) -> tuple[progress.HostSummary, int]:
        """Gets the run a Mac, and brings it to where it was. Returns the steps done again."""
        try:
            found = await self._settle(c, moves)
        except (Refused, APIError) as e:
            await c.user.fails(e)
            raise
        c.user.begins(c.team.worked)
        return found

    async def _settle(self, c: Computer, moves: bool) -> tuple[progress.HostSummary, int]:
        if not c.moving.calls.whole:
            raise Refused(FULL)
        began, tried = time.monotonic(), {}
        while c.ended is None:
            try:
                team = await self._pick(c, tried)
            except Refused as e:
                # Once it waits, it's no reason to give up that every Mac is offline for a moment.
                waits = moves or c.waits_for is not None or isinstance(e, NoMacNow)
                if not waits or time.monotonic() - began > WAIT_AT_MOST_S:
                    raise
                tried = {}
                await self._wait(c, e)
                continue
            first = team.hands[0].place
            c.user.is_at(first.name, first.id)
            try:
                info = await first.info()
                await c.moving.begin(team)
                c.team, c.session_id = team, team.hands[0].session_id
                if c.sharing.shape is not None:
                    team.across_bytes = 2 * c.sharing.shape.width
                team.be_patient(SAME_MAC_S)
                again = await c.moving.do_again(team)
            except (APIError, Refused) as e:
                self._leave(c, team)
                code = getattr(e, "code", None)
                if code not in SAID_NO | LOST and not (moves and code == "gpu_failed"):
                    raise
                who = team.to_blame or [first.id]
                tried |= dict.fromkeys(who, e)
                if code in NOT_THERE_AGAIN | TOO_SMALL:
                    c.not_there |= dict.fromkeys(who, e.message)
                continue
            if c.ended is None:
                c.waits_for = None
                return progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb), again
        raise Refused(c.ended)

    async def _pick(self, c: Computer, tried: dict[str, APIError]) -> Team:
        only = c.moving.only_on()
        async with self._picking:
            need = c.user.need()
            need.taken = [mac for other in self.computers if other is not c for mac in other.macs]
            need.not_on = list(c.not_there)
            hands = await self.find(need, only, {mac: e.code for mac, e in tried.items()})
            team = Team(hands, c.lost)
            macs = [hand.id for hand in team.hands]
            never = next((c.not_there[mac] for mac in macs if mac in c.not_there), c.ended)
            if never or any(mac in tried for mac in macs):
                await team.close()
                if never:
                    raise Refused(never)
                raise NoMacNow(next(tried[mac].message for mac in macs if mac in tried))
            c.macs = macs
            return team

    async def _wait(self, c: Computer, no: Refused) -> None:
        """For a Mac: until it's worth asking again."""
        why, wait_s = str(no), getattr(no, "wait_s", None)
        if wait_s is None and await self._make_room(c):
            return
        waits = [other for other in self.computers if other.waits_for is not None or other is c]
        waits.sort(key=lambda other: -models.need_gb(other.user.base_model))
        if why != c.waits_for:
            c.waits_for = why
            c.user.tell(progress.Waiting(reason=getattr(no, "reason", "no_mac"), why=why))
        with contextlib.suppress(TimeoutError):
            # The one that needs the most memory asks first.
            async with asyncio.timeout(wait_s or WAIT_S + 0.02 * waits.index(c)):
                await c.stopped()

    async def _make_room(self, c: Computer) -> bool:
        """Another run may be over without having said so. Or it's one that this script doesn't use
        now: a script that needs two would otherwise wait forever with one Mac."""
        others = [other for other in self.computers if other is not c and other.ended is None]
        for other in others:
            if await other.user.gives_up(QUIET_S):
                return True
        quiet = [(s, other) for other in others if (s := other.user.quiet_s) is not None]
        for quiet_s, other in sorted(quiet, key=lambda one: -one[0]):
            enough = quiet_s > (0 if c.user.goes_on_from(other.user) else QUIET_S)
            if enough and c.user.belongs_with(other.user) and await self._lend(other):
                return True
        return False

    async def _lend(self, c: Computer) -> bool:
        if c.user.quiet_s is None or c.team is None or c.order.locked():
            return False
        async with c.order:
            await c.moving.keep_all()
            if c.team is None or c.ended:
                return False
            c.lent = True
            self._leave(c)
            c.user.tell(progress.Waiting(reason="lent", why=LENT))
            return True

    def gone(self, c: Computer, e: APIError) -> None:
        """Its Mac is."""
        why = NO_LONGER_THERE if e.code == "session_not_found" else e.message
        if e.code in NOT_THERE_AGAIN:
            c.not_there |= dict.fromkeys(c.team.to_blame, why)
        c.user.tell(progress.Waiting(reason="moving", why=why))
        self._leave(c)

    def _leave(self, c: Computer, team: Team | None = None) -> None:
        """Whenever those Macs can be reached again, they're told that they're free."""
        team = team or c.team
        self.speeds.keep()
        c.team, c.macs, c.session_id = None, [], ""
        for hand in team.hands if team is not None else []:
            if helper := c.helpers.get(hand.id):
                helper.hand = None if helper.why_gone else _anew(hand)
            else:
                self.free(hand)

    def free(self, hand: Hand) -> None:
        async def tell() -> None:
            hand.place.patience_s = LEFT_FOR_S
            if hand.session_id:
                with contextlib.suppress(APIError):
                    await hand.place.end(hand.session_id)
            await hand.place.close()

        self.soon(tell())

    def soon(self, work: Coroutine[Any, Any, None], to_the_end: bool = False) -> asyncio.Task:
        """``to_the_end``: also if PostLab quits meanwhile."""
        task = asyncio.create_task(work, name=TO_THE_END if to_the_end else None)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _anew(hand: Hand) -> Hand:
    """For another team."""
    return Hand(hand.place, hand.loaded, hand.session_id, hand.room, hand.speed)
