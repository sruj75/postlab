"""Another Mac that works for a run, and gives way as soon as anybody's run wants it. It writes
answers (SPEC-rl), for which it gets the weights through this Mac. And it trains with the run's own
Mac, if that makes the steps faster (SPEC-shared-batches). ``Help`` looks for such Macs."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from postlab import _types as types
from postlab import models
from postlab._client import APIError
from postlab._refused import Refused
from postlab.network.answers import Gone, NotNow, Writer
from postlab.network.place import LORA_ALPHA, NOT_THERE_AGAIN, TOO_SMALL, Place
from postlab.network.sharing import MOVES, TOO_SOON_S
from postlab.network.team import Hand, Team

if TYPE_CHECKING:
    from postlab.network.computer import Computer
    from postlab.network.network import Network

LOOK_EVERY_S = 1.0  # for a Mac that could help
HELP_FROM_S = 4.0  # when each Mac, with one more, would still write for so long
NO_HELP_FOR_S = 15.0  # one that was busy, or gave way
KEPT_WEIGHTS = 2  # on a helper, the newest: a script may still ask the ones from before
PATIENCE_S = 10.0  # another Mac writes its answers meanwhile
NOT_WANTED_S = 5 * 60.0  # one that hasn't been of use for so long is let go
# Nothing is wrong with the Mac: it's only the question, and the others would say the same.
_THE_QUESTION = (413, 422)


class Helper:
    def __init__(self, computer: Computer, place: Place, layers: types.Layers | None = None):
        """``layers``: if it only trains, and has no more of the model than these."""
        self.computer, self.place, self.layers = computer, place, layers
        self.met: Any = None  # the team to which its way is measured
        self.meeting: asyncio.Task | None = None
        self.session_id = ""
        self.hand: Hand | None = None  # once it has the model
        self.why_gone = ""
        self.ready_at = 0.0
        self.no_way = ""  # to the others: it can only write
        self.writer = Writer(self.write, self.drop, self.bring_s, helps=True)
        self._weights: OrderedDict[Any, asyncio.Task[str]] = OrderedDict()  # by sampler
        self._since: dict[Any, float] = {}
        self.took_s = 0.0  # seconds to bring weights there, the last time

    async def begin(self) -> None:
        """Its first download of the model can take minutes. The run doesn't wait for it."""
        self.place.patience_s = PATIENCE_S
        run = self.computer.user
        made = await self.place.create(
            types.CreateSessionRequest(
                base_model=models.file_for(run.base_model),
                lora_alpha=LORA_ALPHA,
                helping=True,
                layers=self.layers,
                **run.lora,
            )
        )
        self.session_id = made.session_id
        self.hand = Hand(self.place, self.layers)
        self.hand.began(made)
        self.ready_at = time.monotonic()

    def meets(self, team: Team) -> bool:
        """Whether it's known how fast its way to them is. That's found out while the run goes
        on, which never waits for a Mac that may be of no use."""
        if self.meeting is None and self.met is not team:
            self.meeting = asyncio.create_task(self._meet(team))
        return self.met is team

    async def _meet(self, team: Team) -> None:
        try:
            await team.meet(self.hand)
            self.met = team
        except APIError as e:
            if e.code == "no_way" or getattr(e, "hand", None) is self.hand:
                self.no_way = e.message
        finally:
            self.meeting = None

    async def stays(self) -> None:
        """The run's own Mac is gone, so this one is it now."""
        with contextlib.suppress(APIError):
            await self.place.stays(self.session_id)

    async def end(self) -> None:
        if self.meeting is not None:
            self.meeting.cancel()
        for task in self._weights.values():
            task.cancel()
        with contextlib.suppress(APIError):
            for sampler in list(self._weights):
                await self._forget(sampler)
            if self.session_id:
                await self.place.end(self.session_id)
        await self.place.close()

    # The weights

    def bring_s(self, sampler: Any) -> float:
        """Seconds until it can write with them, as far as we know."""
        if sampler.saved is None:
            return 0.0
        task = self._weights.get(sampler)
        if task is None:
            return self.took_s
        if task.done():
            return 0.0
        return max(self.took_s - (time.monotonic() - self._since[sampler]), 0.05)

    def bring(self, sampler: Any) -> asyncio.Task[str]:
        """Starts right after they're saved, if it wrote the last time too."""
        if sampler not in self._weights:
            self._since[sampler] = time.monotonic()
            self._weights[sampler] = asyncio.create_task(self._bring(sampler))
            self._weights[sampler].add_done_callback(_seen)
            for old in list(self._weights)[:-KEPT_WEIGHTS]:
                if self._weights[old].done():
                    asyncio.create_task(self._forget(old)).add_done_callback(_seen)
        return self._weights[sampler]

    async def _bring(self, sampler: Any) -> str:
        if (path := sampler.saved.on.get(self.place.id)) is not None:
            return path  # it trained them too
        began = time.monotonic()
        folder: Path = await self.computer.moving.weights_here(sampler)
        path = await self.place.send_state(folder)
        self.took_s = time.monotonic() - began
        return path

    async def _forget(self, sampler: Any) -> None:
        task = self._weights.pop(sampler, None)
        self._since.pop(sampler, None)
        if task is None or not task.done() or task.cancelled() or task.exception() is not None:
            return
        if (path := task.result()) != sampler.saved.on.get(self.place.id):
            await self.place.forget(path)

    # Writing

    async def write(self, sampler: Any, asks: list[types.Ask], name: str) -> types.AnswersResponse:
        which: dict[str, str] = {"base_model": models.file_for(self.computer.user.base_model)}
        try:
            if sampler.saved is not None:
                which = {"model_path": await asyncio.shield(self.bring(sampler))}
            return await self.place.answer(
                types.AnswersRequest(asks=asks, session_id=self.session_id, id=name, **which)
            )
        except (Refused, OSError, ValueError) as e:  # the run's Mac doesn't have them now
            await self._forget(sampler)
            raise NotNow from e
        except APIError as e:
            if e.status in _THE_QUESTION:
                raise
            self.why_gone = e.code
            raise Gone(str(e)) from e
        except RuntimeError as e:  # its connection was closed: the run is over
            raise Gone(str(e)) from e

    async def drop(self, name: str) -> float | None:
        return await self.place.not_needed(self.session_id, name)

    @property
    def is_of_use(self) -> bool:
        """For writing."""
        if self.layers is not None or self.computer.answers is None:
            return False
        busy = self.writer.group is not None
        return busy or time.monotonic() - self.writer.wrote_at < NOT_WANTED_S

    @property
    def may_train(self) -> bool:
        """As far as anybody knows by now."""
        if self.hand is None:
            return True
        team, since = self.computer.team, time.monotonic() - self.ready_at
        if team is None or not team.last.examples or since > NOT_WANTED_S:
            return False
        return not self.no_way and self.place.id not in self.computer.sharing.no_use()


class Help:
    """Idle Macs go to the run that has the most left to do, one after another."""

    def __init__(self, network: Network) -> None:
        self.network = network

    async def go_on(self) -> None:
        while True:
            await asyncio.sleep(LOOK_EVERY_S)
            for c in self.network.computers:
                self._let_go(c)
            while (c := self._most_to_write()) is not None and await self._get(c):
                pass
            while (c := self._most_to_train()) is not None and await self._get(c, to_train=True):
                pass

    @staticmethod
    def _let_go(c: Computer) -> None:
        """Those that are of no use any more."""
        for mac, helper in list(c.helpers.items()):
            if helper.why_gone and helper.why_gone != MOVES:
                ever = helper.why_gone in NOT_THERE_AGAIN | TOO_SMALL
                c.no_help[mac] = float("inf") if ever else time.monotonic() + NO_HELP_FOR_S
            trains = c.team is not None and helper.hand in c.team.hands
            if helper.why_gone or not (trains or helper.may_train or helper.is_of_use):
                c.let_go(helper)

    def _most_to_write(self) -> Computer | None:
        def for_each(c: Computer) -> float:
            """How long all of them would write, with one more."""
            coming = [
                h
                for h in c.helpers.values()
                if h.layers is None and h.writer not in c.answers.writers
            ]
            there = len(c.answers.writers)
            return c.answers.left_s() * there / (there + len(coming) + 1)

        asked = [c for c in self.network.computers if c.answers is not None and c.ended is None]
        most = max(asked, key=for_each, default=None)
        return most if most is not None and for_each(most) >= HELP_FROM_S else None

    def _most_to_train(self) -> Computer | None:
        """The one with the longest steps, if another Mac would make them faster."""
        if any(c.waits_for for c in self.network.computers):
            return None
        train = [c for c in self.network.computers if c.team is not None and c.ended is None]
        for c in sorted(train, key=lambda c: -c.team.last.computing):
            if c.sharing.wants_another(c.team, self._coming(c), c.user.steps_left):
                return c
        return None

    @staticmethod
    def _coming(c: Computer) -> list[Hand]:
        """Macs that will probably take part soon."""
        some = [h for h in c.helpers.values() if h.may_train and not h.why_gone]
        hands = [h.hand or Hand(h.place, h.layers) for h in some]
        return [hand for hand in hands if hand not in c.team.hands]

    async def _get(self, c: Computer, to_train: bool = False) -> bool:
        now = time.monotonic()
        no = {mac for mac, until in c.no_help.items() if until > now} | c.sharing.no_use()
        for other in self.network.computers:
            no |= {*other.macs, *other.helpers}
        need = c.user.need()
        need.not_on = list(no)
        place = self.network.helper(need, to_train)
        if place is None:
            return False
        layers = None
        if to_train and c.team is not None:
            coming, count = self._coming(c), c.team.count
            layers = c.sharing.layers_for(c.team, coming, c.user.steps_left, place)
            if layers is None:
                c.sharing.not_soon(place.id, TOO_SOON_S)
                await place.close()
                return True  # another one may be faster, or have more room
            layers = None if layers == (0, count) else layers
        c.helpers[place.id] = helper = Helper(c, place, layers)
        self.network.soon(self._join(c, helper))
        return True

    @staticmethod
    async def _join(c: Computer, helper: Helper) -> None:
        try:
            await helper.begin()
        except (APIError, RuntimeError) as e:  # the second: it was let go meanwhile
            helper.why_gone = getattr(e, "code", "closed")
            return
        if c.ended or c.helpers.get(helper.place.id) is not helper:
            await helper.end()
            return
        helper.writer.wrote_at = time.monotonic()
        if c.answers is not None and helper.layers is None:
            c.answers.join(helper.writer)


def _seen(task: asyncio.Task) -> None:
    """Whoever needs it gets the error. Nobody may be left who does."""
    if not task.cancelled():
        task.exception()
