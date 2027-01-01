"""All the Macs of one run. It asks for a step or for answers, and doesn't know who did them."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from postlab import _types as types
from postlab import models, progress
from postlab._client import RETRY_BUDGET_S, APIError
from postlab._refused import Refused
from postlab.network.answers import Answers, NotNow, Writer
from postlab.network.helping import Helper
from postlab.network.moving import Moving, Sampler, Saved
from postlab.network.pick import Need
from postlab.network.place import LOST, TooSlow
from postlab.network.sharing import Sharing
from postlab.network.team import CANT_WRITE, Hand, Team

if TYPE_CHECKING:
    from postlab.network.network import Network


class User(Protocol):
    """What Network has to know of a run, and asks of it."""

    base_model: str
    lora: dict[str, Any]
    step: int  # how many are done
    steps_left: int
    states: list[Saved]  # the newest last. They come to this Mac by themselves
    quiet_s: float | None  # since its last call was answered. None: one is under way

    def need(self) -> Need: ...

    async def fails(self, e: Exception) -> None:
        """No Mac takes it, now or later. That ends it."""

    def belongs_with(self, other: Any) -> bool:
        """The same script has both, so if one waits for the other's Mac, it waits forever."""

    def goes_on_from(self, other: Any) -> bool: ...

    async def gives_up(self, quiet_s: float) -> bool:
        """Ends if it's over without having said so, or was only asked, and not for so long."""

    def came(self, saved: Saved) -> None:
        """It's on this Mac now."""

    # For its page

    def begins(self, worked: float | None) -> None:
        """On its Macs, which have computed for so many seconds by then."""

    def moved(self, host: progress.HostSummary, again: int) -> None:
        """``again``: the steps that were done once more."""

    def stepped(self, lr: float, worked: float | None, tokens: int) -> progress.Step:
        """``worked``: seconds that its Macs have computed so far."""

    def saved(self, saved: Saved) -> None: ...

    def tell(self, event: Any) -> None: ...

    def is_at(self, mac: str, mac_id: str) -> None: ...

    def wrote(
        self,
        mac: str,
        used: list[types.SampledSequence],
        tokens: int,
        seconds: float,
        weights_s: float,
    ) -> None:
        """Answers. ``weights_s``: to bring the weights there, if it only helps."""

    def computed_answers(self, seconds: float) -> None:
        """The Mac that trains it did, for so long."""


class Computer:
    network: Network  # from when its run begins

    def __init__(self, user: User) -> None:
        self.user = user
        self.order = asyncio.Lock()  # one call of the run at a time, and none while it moves
        self.team: Team | None = None
        self.macs: list[str] = []  # the IDs of those that it can't do without
        self.session_id = ""  # on the first of them
        self.moving = Moving(self)
        self._starting: asyncio.Task | None = None  # or moving
        self.sharing = Sharing(user.base_model)
        self.answers: Answers | None = None  # once some are asked for
        self.helpers: dict[str, Helper] = {}  # other Macs that work for it, by their ID
        self.no_help: dict[str, float] = {}  # Macs that can't for now, and until when
        self.waits_for: str | None = None  # why it has no Mac now
        self.lent = False  # its Mac, to another run
        self.not_there: dict[str, str] = {}  # Macs that won't do for it, and what they said
        self.ended: str | None = None  # why, if its run has
        self._ending = asyncio.Event()  # the same, to wait for

    def there(self) -> Team:
        if self.ended:
            raise Refused(self.ended)
        if self.team is None:
            raise Refused("This run never started. See the error of the call that made it.")
        return self.team

    @property
    def can_write(self) -> bool:
        return bool(self.there().writers)

    # The end

    def stop(self, why: str) -> None:
        """Nothing new begins."""
        self.ended = why
        self._ending.set()
        if self.answers is not None:
            self.answers.close()
        for helper in list(self.helpers.values()):
            self.let_go(helper)

    async def stopped(self) -> None:
        await self._ending.wait()

    async def end(self) -> None:
        """Its Macs are free. One that's gone already frees itself soon."""
        if self._starting not in (None, asyncio.current_task()):
            await asyncio.gather(self._starting, return_exceptions=True)
        if self.team is not None:
            self.team.be_patient(RETRY_BUDGET_S)
            await self.team.end()

    def close(self) -> None:
        """What the run needed to go on is deleted. Its states that aren't here yet still come."""
        self.moving.close()
        self.network.soon(self._last_states())

    async def _last_states(self) -> None:
        try:
            await self.moving.bring_the_rest()
        finally:
            if self.team is not None:
                await self.team.close()

    # Steps

    def start(self, folder: Path, origin: tuple[Saved, bool] | None) -> None:
        """``folder``: for what the run needs to go on at another Mac. ``origin``: the state it
        begins with, and whether with Adam's memory."""
        self.moving.start(folder, origin)

    async def whole(self, work: Coroutine[Any, Any, None]) -> None:
        """Not stopped halfway: the Mac would go on loading the model, for nobody. The caller has
        ``order``, here and below."""
        self._starting = asyncio.create_task(work)
        await asyncio.shield(self._starting)

    async def _go_on(self, e: APIError | None) -> None:
        """At another Mac: its own is gone, or lent (None)."""

        async def work() -> None:
            self.lent = False
            if e is not None:
                self.network.gone(self, e)
            self.user.moved(*await self.network.settle(self, moves=True))
            self.moving.bring_soon()

        await self.whole(work())

    async def _awake(self) -> None:
        """If it lent its Mac, it needs one again."""
        if self.lent and not self.ended:
            await self._go_on(None)

    async def _there(self, work: Callable[[Team], Awaitable[Any]]) -> Any:
        """Does it on the run's Macs, or on the next one if they're gone."""
        while True:
            await self._awake()
            team = self.there()
            try:
                return await work(team)
            except APIError as e:
                if e.code not in LOST or self.ended:
                    raise
                await self._go_on(e)

    async def forward_backward(
        self, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        async with self.order:
            out = await self._there(lambda team: team.batch(ask, forward_only))
            if not forward_only:
                self.moving.did("train", ask.model_dump_json().encode())
            return out

    async def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        async with self.order:
            out = await self._there(lambda team: team.optim_step(params))
            self.moving.did("step", params.model_dump_json().encode())
            team = self.team
            step = self.user.stepped(params.learning_rate, team.worked, team.last.tokens)
            await self._stepped(step)
            await self.moving.copy_if_due()
            return out

    async def _stepped(self, step: progress.Step) -> None:
        """Right after one. Between two, the Macs that take part may change."""
        team = self.team
        trained = self.sharing.of_step(team, step.step, self.user.base_model)
        if trained is not None:
            self.user.tell(trained)
        self.network.saw(self.user.base_model, team.last.macs[0].hand.id, step, trained)
        there = [h for h in self.helpers.values() if h.hand is not None and not h.why_gone]
        new = [h for h in there if h.hand not in team.hands and h.may_train]
        try:
            ready = [h.hand for h in new if h.meets(team)]
            self.sharing.writes = self.answers is not None
            await self.sharing.between_steps(team, ready, self.user.steps_left)
        except APIError as e:
            if e.code not in LOST:
                raise
            await self._go_on(e)

    def lost(self, hand: Hand) -> None:
        """The others train the run without it."""
        if helper := self.helpers.get(hand.id):
            helper.why_gone = helper.why_gone or hand.lost.code
            return
        self.network.free(hand)
        own = [h for h in self.team.hands if h.id not in self.helpers]
        for other in self.team.hands:
            if self.team.cover(own):
                break
            if other in own or self.team.cover_more(own, other) == 0:
                continue
            # From now on the run is there, and nobody else's takes its place.
            helper = self.helpers.pop(other.id)
            if self.answers is not None:
                self.answers.leave(helper.writer)
            self.network.soon(helper.stays())
            own.append(other)
        first, macs = self.team.hands[0], [h.id for h in own]
        if set(macs) - {*self.macs}:
            self.network.soon(self._said(own[-1], hand.lost.message))
        self.macs, self.session_id = macs, first.session_id
        self.user.is_at(first.place.name, first.id)

    async def _said(self, first: Hand, why: str) -> None:
        """The run never stopped, but its page tells where it is now."""
        step = self.user.step
        with contextlib.suppress(APIError):
            info = await first.place.info()
            if self.ended is None and first.id in self.macs:
                self.user.tell(progress.Waiting(reason="moving", why=why))
                host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
                self.user.tell(progress.Moved(step=step, again=0, host=host))

    def let_go(self, helper: Helper) -> None:
        self.helpers.pop(helper.place.id, None)
        if self.team is not None and helper.hand is not None:
            self.team.not_coming(helper.hand)
        if self.answers is not None:
            self.answers.leave(helper.writer)
        self.network.soon(helper.end(), to_the_end=True)

    # States

    async def _save(self, saved: Saved) -> None:
        async def work(team: Team) -> None:
            saved.on = await team.save(saved.kind, saved.name)

        await self._there(work)
        self.moving.did("save", json.dumps({"kind": saved.kind, "name": saved.name}).encode())

    async def save(self, saved: Saved) -> None:
        async with self.order:
            await self._save(saved)
            self.user.saved(saved)
            self.moving.bring_soon()

    async def save_live(self, sampler: Sampler, saved: Saved) -> None:
        """Without a name, to sample from. Only the newest few stay on the Mac."""
        async with self.order:
            self.moving.make_room(saved)
            sampler.saved = saved
            await self._save(saved)
            self.moving.live.append(sampler)
        for helper in self.helpers.values() if self.answers is not None else ():
            if helper.writer in self.answers.writers and helper.is_of_use:
                helper.bring(sampler)

    async def weights_now(self) -> Path:
        """On this Mac. The caller deletes the folder."""
        folder = self.moving.calls.folder / "external"

        async def work(team: Team) -> None:
            on = await team.save("sampler_weights", "postlab-external")
            await team.fetch_state(on, folder)

        async with self.order:
            try:
                await self._there(work)
            except TooSlow:
                raise Refused("That Mac is too slow to bring the weights here.") from None
        return folder

    def forget(self, saved: Saved) -> None:
        """It was deleted."""
        if self.team is not None and self.ended is None:
            self.network.soon(self.team.forget_state(dict(saved.on)))

    async def result(self, saved: Saved, folder: Path) -> tuple[progress.Adapter, str | None]:
        return await self.moving.result(saved, folder)

    # Answers

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        if self.answers is None:
            self.answers = Answers(lambda sampler: sampler.now, self._wrote)
            self.answers.join(Writer(self._write, self._drop))
            for helper in self.helpers.values():  # they train already
                if helper.hand is not None and helper.layers is None:
                    self.answers.join(helper.writer)
        return await self.answers.ask(sampler, ask)

    def _wrote(
        self, writer: Writer, used: list[types.SampledSequence], tokens: int, seconds: float
    ) -> None:
        helper = next((h for h in self.helpers.values() if h.writer is writer), None)
        mac = helper.place.name if helper else self.team.name if self.team else ""
        self.user.wrote(mac, used, tokens, seconds, helper.took_s if helper else 0.0)

    async def _drop(self, name: str) -> float | None:
        hand = self._writes(self.there())
        return await hand.place.not_needed(hand.session_id, name)

    @staticmethod
    def _writes(team: Team) -> Hand:
        if not team.writers:
            raise Refused(CANT_WRITE)
        return (team.whole or team.writers)[0]

    async def _write(
        self, sampler: Sampler, asks: list[types.Ask], name: str
    ) -> types.AnswersResponse:
        """On the first Mac that trains the run."""
        while True:
            if self.team is None and not self.ended:
                async with self.order:  # it's moving
                    await self._awake()
            team = self.there()
            hand = self._writes(team)
            place = hand.place
            # Checked each time: new weights may have taken this one's file meanwhile.
            if sampler.gone:
                if sampler.newest and sampler.now is not sampler:
                    raise NotNow  # with the ones that are the newest by now
                raise Refused(sampler.gone)
            try:
                which = {"base_model": models.file_for(self.user.base_model)}
                if sampler.saved is not None:
                    which = {"model_path": await self.moving.path_of(sampler.saved, place)}
                which |= {"session_id": hand.session_id, "id": name}
                before = place.worked
                out = await place.answer(types.AnswersRequest(asks=asks, **which))
                if place.worked is not None:
                    self.user.computed_answers(place.worked - (before or 0.0))
                return out
            except (APIError, RuntimeError) as e:  # the second: that way was closed meanwhile
                if self.ended:
                    raise
                if self.team is not team:
                    continue
                code = getattr(e, "code", None)
                if code == "checkpoint_not_found" and sampler.saved and sampler.saved.here:
                    sampler.saved.on.pop(place.id, None)
                    continue
                if code not in LOST:
                    raise
                hand.lost = e
                if team.whole:  # the others go on with the training too
                    continue
                async with self.order:  # the run's own calls notice by themselves
                    if self.team is team and not self.ended:
                        await self._go_on(e)
