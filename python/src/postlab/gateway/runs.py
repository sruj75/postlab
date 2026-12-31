"""Runs: their Macs, the order of their calls, and how big batches are cut (SPEC-gateway). When a
run's Mac is gone, it goes on at another with the same numbers (SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import random
import secrets
import shutil
import signal
import sys
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from postlab import _types as types
from postlab import models, progress
from postlab._client import RETRY_BUDGET_S, APIError
from postlab._parent import alive
from postlab.gateway import place as places
from postlab.gateway.answers import Answers, NotNow, Writer
from postlab.gateway.helping import Helper
from postlab.gateway.journal import Journal, Numbers, Say
from postlab.gateway.keep import Keep
from postlab.gateway.place import LORA_ALPHA, LOST, Place
from postlab.gateway.recordings import Recordings
from postlab.gateway.sharing import MOVES, TOO_SOON_S, Sharing
from postlab.gateway.shelf import Kind, Shelf, check_name, now, size_of, until
from postlab.gateway.shown import Shown
from postlab.gateway.team import CANT_WRITE, Hand, Team
from postlab.gateway.wire import KEPT, STOPPED, Refused

RESTARTED = "PostLab was restarted, which ended this run."
CARRIED_ON = "This run was carried on from a saved state by a newer one."
KEEP_ANSWERS = 1000  # the SDK asks again for one it didn't get
LIVE_SAMPLERS = 8  # sampling clients made without a name: each is a file on the Mac
# The SDK says every 10 s that the script is there. In time.monotonic(), which stops while this
# Mac sleeps: that time doesn't count.
SILENT_S = 5 * 60.0  # then the run is over
GONE_S = 35.0  # the same, when another run waits for a Mac
KEPT_FOR_S = 24 * 3600  # saved states, by the engine
SAME_MAC_S = 120.0  # a closed lid or a change of Wi-Fi is usually over by then
WAIT_S = 2.0  # between two looks for a Mac
AFTER_A_NO_S = 1.0, 6.0  # the same after one of several Macs said no: some moment in between
WAIT_AT_MOST_S = 24 * 3600.0
QUIET_S = 10.0  # then a run lends its Mac to another one of the same script
COPY_EVERY_S = 10 * 60.0
UNKNOWN_STEPS = 20  # that a script is taken to have left, if it doesn't say
HELP_EVERY_S = 1.0  # between two looks for a Mac that could help a run with its answers
HELP_FROM_S = 4.0  # when each Mac, with one more, would still write for so long
NO_HELP_FOR_S = 15.0  # one that was busy, or gave way
SLOW_FOR_S = 30 * 60.0  # then a copy is tried again
LEFT_FOR_S = 31 * 60.0  # by then a Mac has freed itself of a run that left it
KEEP_FREE = 5 * 2**30  # with less on this Mac's disk, no more copies
FULL = (
    "This Mac's disk was full, so PostLab couldn't keep what the run needs to go on at another Mac."
)
TOO_OLD = (
    f"This sampling client is too old. Of those made without a name, the newest {LIVE_SAMPLERS} "
    "work. Use save_weights_for_sampler(name) to keep one."
)
GONE_WITH_ITS_MAC = (
    "These weights were only on a Mac that left. Make a new sampling client from the training one."
)
LENT = "Its script is using this Mac for another run. It goes on here when it's called again."
# A Mac that says no before the first step, in the engine's codes: another may say yes. The same
# as the app's ``Cant::refusal`` for its own jobs.
SAID_NO = {
    "no_way",
    "busy",
    "on_battery",
    "low_battery",
    "not_available",
    "insufficient_memory",
    "unavailable",
    "unauthorized",
}
NO_LONGER_THERE = (
    "The Mac no longer has this run in its memory. It frees it after 30 minutes without a call, "
    "or when PostLab is restarted there."
)
NOT_ASKED = "Nobody asked it anything for 5 minutes."
GAVE_WAY = "A run of yours needed the Mac."
CUT_OFF = "The run's process on this Mac ended early."
# The run is gone from that Mac, or the Mac itself is. Its owner may have wanted that, so it isn't
# asked again.
NOT_THERE_AGAIN = {"stopped_by_host", "unauthorized", "not_connected"}
TOO_SMALL = {"insufficient_memory", "gpu_failed"}

SAVED = {"weights": "save_weights", "sampler_weights": "save_weights_for_sampler"}

# (run, the only Mac that will do or None, the last one's refusal or None) → a Mac, or several with
# some layers each, ``NoMacNow`` if one may get free, or ``Refused``
FindPlace = Callable[["Run", str | None, str | None], Awaitable[Place | list[Hand]]]
# Not the Macs with these IDs. None: there's no other that's idle and fits.
FindHelper = Callable[["Run", list[str], bool], Awaitable[Place | None]]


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


@dataclass
class Script:
    """What Tinker calls a session: one ``ServiceClient`` in the user's code."""

    id: str
    name: str | None
    metadata: dict[str, str]
    pid: int | None = None
    project: str | None = None
    created: datetime = field(default_factory=now)
    said: str | None = None  # how it ended, in its own word
    before: bool = False  # it's from before PostLab was restarted
    only_asks: bool = False  # it isn't one: somebody asks a model that no run is training
    seen: float = field(default_factory=time.monotonic)

    def to_keep(self) -> dict[str, Any]:
        kept = {"name": self.name, "metadata": self.metadata, "project": self.project}
        return {**kept, "created": self.created.isoformat(), "said": self.said}

    @classmethod
    def kept(cls, id: str, about: dict[str, Any]) -> Script:
        about["created"] = datetime.fromisoformat(about["created"])
        return cls(id, before=True, **about)

    @property
    def goes_on(self) -> bool:
        return not self.before and self.said is None and self.why_over() is None

    def is_there(self) -> None:
        self.seen = time.monotonic()

    def silent_for(self) -> float:
        return time.monotonic() - self.seen

    def why_over(self) -> str | None:
        """None: as far as we know it's still running."""
        if self.pid is not None and not alive(self.pid):
            return "The script ended."
        if self.silent_for() > SILENT_S:
            return NOT_ASKED if self.only_asks else "The script went silent for 5 minutes."
        return None

    def is_same_run(self, other: Script) -> bool:
        """A recipe's run, from the same process: after a call that failed it starts anew."""
        mine, theirs = (s.metadata.get("attempt") for s in (self, other))
        same = self.metadata.get("training_run_id") == other.metadata.get("training_run_id")
        return mine is not None and mine == theirs and same

    def end(self, why: str, said: str | None = None, detail: str | None = None) -> Any:
        """How its run ended. Only the user knows if their own script was through. A recipe says
        so (``said``), so one that's gone without a word was cut off."""
        if "training_run_id" not in self.metadata or said == "success":
            return progress.Done(why=why)
        if said == "interrupted":
            return progress.Cancelled(step=0, why=why)
        if said == "errored":
            return progress.Error(code="recipe_failed", message=detail or "Its log says why.")
        return progress.Error(code="cut_off", message=CUT_OFF)


@dataclass(eq=False)
class Saved:
    """A saved state. ``kind`` is Tinker's word in the path."""

    run: Run
    kind: Kind
    name: str
    metadata: dict[str, str] | None
    on: dict[str, str] = field(default_factory=dict)  # Macs that have it: the engine's own path
    here: Path | None = None  # on this Mac, whole
    time: datetime = field(default_factory=now)
    expires: datetime | None = None
    size: int | None = None  # in bytes, once it's here

    @property
    def path(self) -> str:
        return f"tinker://{self.run.id}/{self.kind}/{self.name}"

    @property
    def there(self) -> bool:
        return bool(self.on or self.here)

    def copy_for(self, run: Run, expires: datetime | None) -> Saved:
        return Saved(run, self.kind, self.name, self.metadata, expires=expires)


@dataclass(eq=False)
class Sampler:
    """What a ``SamplingClient`` asks: the model as it was saved, or untrained."""

    id: str
    script: Script
    base_model: str
    run: Run | None = None
    saved: Saved | None = None
    path: str | None = None
    gone: str | None = None  # why it no longer works
    at: Run | None = None  # the one whose Mac it asks
    newest: bool = False  # always the weights that the run saved last this way ("inflight")

    @property
    def now(self) -> Sampler:
        """Whose weights an answer that begins now is written with."""
        return self.saved.run.newest if self.newest and self.saved is not None else self


class Run:
    """What Tinker calls a model: one adapter being trained, on one Mac at a time."""

    def __init__(
        self,
        script: Script,
        number: int,
        base_model: str,
        lora: dict[str, Any],
        metadata: dict[str, str] | None = None,
    ):
        self.id = f"{script.id}:train:{number}"  # the SDK works this out by itself too
        self.script, self.base_model, self.lora = script, base_model, lora
        self.metadata = metadata
        self.home: Path | None = None  # its saved states are in this folder
        self.made_only_for_states = False
        self.keep_it: Callable[[Run], None] = lambda _: None
        self.asked = now()
        self.team: Team | None = None
        self.step_tokens = 0  # in the last one
        self.macs: list[str] = []  # the IDs of those that it can't do without
        self.session_id = ""  # on the first of them
        self.journal: Journal | None = None
        self.numbers: Numbers | None = None
        self.states: list[Saved] = []
        self.origin: tuple[Saved, bool] | None = None  # what it started from, and Adam's memory?
        self.starting: asyncio.Task | None = None  # or moving
        self.over = asyncio.Event()  # the Mac is free again
        self.last: asyncio.Task | None = None
        self.asking = 0  # questions to its Mac
        self.quiet_since = time.monotonic()  # when its last call was answered
        self.line = self.id  # shared by all runs that go on from one another's states
        self.ended: str | None = None
        self.ending = asyncio.Event()  # the same, to wait for
        self.live: deque[Sampler] = deque()
        self.newest: Sampler | None = None  # to sample from while the training goes on
        # Moving
        self.move: Callable[[Run, APIError | None], Awaitable[None]] | None = None
        self.order = asyncio.Lock()  # one call of the run at a time, and none while it moves
        self.waits_for: str | None = None  # why it has no Mac now
        self.lent = False  # its Mac, to another run
        self.unstepped = False  # gradients that no step has used yet
        self.not_there: dict[str, str] = {}  # Macs that won't do for it, and what they said
        self.calls: Keep | None = None
        self.copied_at = time.monotonic()
        self.copy: tuple[int, dict[str, str], Team] | None = None  # made there, and not here yet
        self.slow_until = 0.0
        self.bringing: asyncio.Task | None = None
        # Writing
        self.answers: Answers | None = None  # once some are asked for
        self.helpers: dict[str, Helper] = {}  # other Macs that write for it, by their ID
        self.no_help: dict[str, float] = {}  # Macs that can't for now, and until when
        self.sharing = Sharing(base_model)
        self._coming: dict[Sampler, asyncio.Task[Path]] = {}  # weights, on their way to this Mac
        # For its page
        self.loss = ""  # the one it learns with
        self.shown: Shown | None = None
        self._showing: asyncio.Task | None = None

    # On a Mac

    async def begin(self, team: Team) -> None:
        """A session there, with what the run had at its last copy, or began with."""
        if self.calls.copy is not None:
            await self._from_here(team, self.calls.copy, True)
        elif self.origin is not None:
            await self._from_saved(team, *self.origin)
        else:
            req = types.CreateSessionRequest(
                base_model=models.file_for(self.base_model), lora_alpha=LORA_ALPHA, **self.lora
            )
            await team.create(req)
        self.team, self.session_id = team, team.hands[0].session_id
        if self.sharing.shape is not None:
            team.across_bytes = 2 * self.sharing.shape.width

    async def _from_here(self, team: Team, state: Path, with_optimizer: bool) -> None:
        brought = await team.send_state(state)
        await team.from_state(brought, with_optimizer)
        await team.forget(brought)

    async def _from_saved(self, team: Team, saved: Saved, with_optimizer: bool) -> None:
        if team.hands[0].layers is not None:
            await self._from_here(team, await self.state_here(saved), with_optimizer)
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

    async def do_again(self) -> int:
        """Every call since that moment. Returns how many steps were among them."""
        steps, team = 0, self.team
        for kind, body in self.calls.since():
            if self.ended:
                raise Refused(self.ended)
            if kind == "train":
                ask = types.ForwardBackwardRequest.model_validate_json(body)
                await team.batch(ask, forward_only=False)
            elif kind == "step":
                await team.optim_step(types.AdamParams.model_validate_json(body))
                steps += 1
            else:
                b = json.loads(body)
                on = await team.save(b["kind"], b["name"])
                for one in (*self.states, *(s.saved for s in self.live)):
                    if (one.kind, one.name) == (b["kind"], b["name"]):
                        one.on |= on
        lost = [s for s in self.live if not team.has(s.saved.on) and s.saved.here is None]
        for sampler in lost:
            sampler.gone = GONE_WITH_ITS_MAC
            self.live.remove(sampler)
        return steps

    async def path_of(self, saved: Saved, place: Place) -> str:
        """The engine's path there. A state it doesn't have is brought."""
        async with place.bringing:
            if place.id not in saved.on:
                saved.on[place.id] = await place.send_state(await self.state_here(saved))
            return saved.on[place.id]

    async def state_here(self, saved: Saved) -> Path:
        """On this Mac, if need be once it has come."""
        coming = saved.run.bringing
        if saved.here is None and coming is not None:
            await asyncio.wait([coming])
        if saved.here is None:
            raise Refused(f"No Mac has {saved.path} any more. {KEPT}")
        return saved.here

    async def _there(self, work: Callable[[Team], Awaitable[Any]]) -> Any:
        """Does it on the run's Macs, or on the next one if they're gone. The caller has
        ``order``."""
        while True:
            await self._awake()
            team = self._team()
            try:
                return await work(team)
            except APIError as e:
                if e.code not in LOST or self.ended:
                    raise
                await self.move(self, e)

    async def _awake(self) -> None:
        """If it lent its Mac, it needs one again. The caller has ``order``."""
        if self.lent and not self.ended:
            await self.move(self, None)

    def keep(self) -> None:
        """What a later PostLab needs to go on from this run's states: where they are."""
        if self.home is not None:
            self.keep_it(self)

    def to_keep(self) -> dict[str, Any]:
        return {
            "home": str(self.home),
            "only_states": self.made_only_for_states,
            "line": self.line,
            "base_model": self.base_model,
            "lora": self.lora,
            "metadata": self.metadata,
            "asked": self.asked.isoformat(),
            "states": [
                {
                    "kind": s.kind,
                    "name": s.name,
                    "metadata": s.metadata,
                    "on": {mac: path for mac, path in s.on.items() if not is_team(mac)},
                    "here": s.here is not None,
                    "time": s.time.isoformat(),
                    "expires": s.expires and s.expires.isoformat(),
                    "size": s.size,
                }
                for s in self.states
            ],
        }

    @classmethod
    def kept(cls, id: str, script: Script, d: dict[str, Any]) -> Run:
        run = cls(script, int(id.rpartition(":")[2]), d["base_model"], d["lora"], d["metadata"])
        run.home, run.made_only_for_states = Path(d["home"]), d["only_states"]
        run.line, run.ended = d["line"], RESTARTED
        run.asked = datetime.fromisoformat(d["asked"])
        run.over.set()
        for s in d["states"]:
            here = run.folder_of(s["kind"], s["name"])
            s["here"] = here if s["here"] and here.is_dir() else None
            s["time"] = datetime.fromisoformat(s["time"])
            s["expires"] = s["expires"] and datetime.fromisoformat(s["expires"])
            if (now() - s["time"]).total_seconds() > KEPT_FOR_S:
                s["on"] = {}
            if s["on"] or s["here"]:
                run.states.append(Saved(run, **s))
        return run

    def folder_of(self, kind: str, name: str) -> Path:
        return self.home / "states" / f"{self.id.replace(':', '-')}-{kind}-{name}"

    def only_for_states(self, home: Path, why: str) -> None:
        """Nothing is ever trained in it."""
        self.home, self.made_only_for_states, self.ended = home, True, why
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.over.set()

    # What the script asks

    async def forward_backward(
        self, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        async with self.order:
            out = await self._there(lambda team: team.batch(ask, forward_only))
            if not forward_only:
                self.calls.add("train", ask.model_dump_json().encode())
                self.unstepped = True
            self.numbers.saw(ask.data, out.metrics, forward_only)
            if not forward_only:
                await self._show(ask)
            return out

    async def _show(self, ask: types.ForwardBackwardRequest) -> None:
        """On the run's page: how it learns, and from which answers."""
        if ask.loss_fn != self.loss:
            self.loss = ask.loss_fn
            self.journal.about(loss=ask.loss_fn)
        if "advantages" in ask.data[0].loss_fn_inputs:
            if self.shown is None:
                self.shown = Shown(self.journal.folder, self.base_model)
            before, step = self._showing, self.numbers.step + 1

            async def work() -> None:
                if before is not None:
                    await asyncio.wait([before])
                await asyncio.to_thread(self.shown.add, step, ask.data)

            self._showing = asyncio.create_task(work())  # the script doesn't wait for it

    async def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        async with self.order:
            out = await self._there(lambda team: team.optim_step(params))
            self.calls.add("step", params.model_dump_json().encode())
            self.unstepped = False
            self.numbers.stepped(params.learning_rate, self.team.worked)
            self.step_tokens = self.team.last.tokens
            now = self.sharing.of_step(self.team, self.numbers.step, self.base_model)
            if now is not None:
                self.journal.add(now)
            await self._share()
            if time.monotonic() - self.copied_at >= COPY_EVERY_S:
                await self.copy_now()
            return out

    async def _share(self) -> None:
        """Between two steps, the Macs that take part may change."""
        team = self.team
        there = [h for h in self.helpers.values() if h.hand is not None and not h.why_gone]
        new = [h for h in there if h.hand not in team.hands and h.may_train]
        try:
            ready = [h.hand for h in new if h.meets(team)]
            self.sharing.writes = self.answers is not None
            await self.sharing.between_steps(team, ready, self.steps_left)
        except APIError as e:
            if e.code not in LOST:
                raise
            await self.move(self, e)

    @property
    def steps_left(self) -> int:
        """A script that doesn't say how many: as many again as it did already."""
        done, steps = self.numbers.step, whole(self.script.metadata.get("steps"))
        return max(steps - done, 1) if steps else max(done, UNKNOWN_STEPS)

    @property
    def tokens_left(self) -> float | None:
        """To train on. None: nothing is known about a step yet."""
        return float(self.step_tokens * self.steps_left) if self.step_tokens else None

    async def _save_there(self, saved: Saved) -> None:
        async def work(team: Team) -> None:
            saved.on = await team.save(saved.kind, saved.name)

        await self._there(work)
        self.calls.add("save", json.dumps({"kind": saved.kind, "name": saved.name}).encode())

    async def save(self, saved: Saved) -> None:
        async with self.order:
            await self._save_there(saved)
            self.states = [s for s in self.states if s.path != saved.path] + [saved]
            self.keep()
            self.numbers.checked()
            self.journal.add(
                progress.Checkpoint(
                    step=self.numbers.step,
                    path=saved.path,
                    kind=saved.kind,
                    time=saved.time.isoformat(),
                )
            )
            self.bring_soon()

    async def adapter_here(self) -> Path:
        """The weights as they are now, on this Mac. The caller deletes the folder."""
        folder = self.calls.folder / "external"

        async def work(team: Team) -> None:
            on = await team.save("sampler_weights", "postlab-external")
            await team.fetch_state(on, folder)

        async with self.order:
            try:
                await self._there(work)
            except places.TooSlow:
                raise Refused("That Mac is too slow to bring the weights here.") from None
        return folder

    async def save_live(self, sampler: Sampler) -> None:
        """Unnamed weights to sample from. Only the newest few stay on the Mac."""
        async with self.order:
            if len(self.live) == LIVE_SAMPLERS:
                self._drop_oldest()
            taken = {s.saved.name for s in self.live}
            names = (f"postlab-live-{i}" for i in range(LIVE_SAMPLERS))
            name = next(name for name in names if name not in taken)
            sampler.saved = Saved(self, "sampler_weights", name, None)
            await self._save_there(sampler.saved)
            self.live.append(sampler)
            if sampler.newest:
                self.newest = sampler
        for helper in self.helpers.values() if self.answers is not None else ():
            if helper.writer in self.answers.writers and helper.is_of_use:
                helper.bring(sampler)

    def _drop_oldest(self) -> None:
        oldest = next(s for s in self.live if s is not self.newest)  # that one may still be asked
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
        team = self._team()
        if not team.has(saved.on):
            raise Refused(f"{team.name} doesn't have these weights.")
        folder = self.calls.folder / f"{saved.name}-{len(self._coming)}"
        try:
            await team.fetch_state(saved.on, folder)
        except (APIError, places.TooSlow) as e:
            raise Refused(f"The weights couldn't be brought here: {e}") from e
        if any(s.saved is saved for s in self.live):  # a named one comes here by itself
            saved.here = folder
        return folder

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        if self.answers is None:
            self.answers = Answers(lambda sampler: sampler.now, self._wrote)
            self.answers.join(Writer(self._write, self._drop))
            for helper in self.helpers.values():  # they train already
                if helper.hand is not None and helper.layers is None:
                    self.answers.join(helper.writer)
        self.asking += 1
        try:
            return await self.answers.ask(sampler, ask)
        finally:
            self.asking -= 1
            self.is_quiet_now()

    def _wrote(
        self, writer: Writer, used: list[types.SampledSequence], tokens: int, seconds: float
    ) -> None:
        helper = next((h for h in self.helpers.values() if h.writer is writer), None)
        mac = helper.place.name if helper else self.team.name if self.team else ""
        one = self.numbers.wrote(mac, used, tokens, seconds)
        if helper is not None and helper.took_s:
            one.weights_s = round(helper.took_s, 1)
        self.numbers.show_written()

    async def _drop(self, name: str) -> float | None:
        hand = self._writes(self._team())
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
            team = self._team()
            hand = self._writes(team)
            place = hand.place
            # Checked each time: new weights may have taken this one's file meanwhile.
            if sampler.gone:
                if sampler.newest and sampler.now is not sampler:
                    raise NotNow  # with the ones that are the newest by now
                raise Refused(sampler.gone)
            try:
                which = {"base_model": models.file_for(self.base_model)}
                if sampler.saved is not None:
                    which = {"model_path": await self.path_of(sampler.saved, place)}
                which |= {"session_id": hand.session_id, "id": name}
                before = place.worked
                out = await place.answer(types.AnswersRequest(asks=asks, **which))
                if place.worked is not None:
                    self.numbers.clock.wrote(place.worked - (before or 0.0))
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
                        await self.move(self, e)

    # Copies, while the training goes on

    async def copy_now(self) -> None:
        """Only right after a step: a state leaves out gradients that no step has used."""
        now = time.monotonic()
        if self.unstepped or self.copy is not None or now < self.slow_until:
            return
        if shutil.disk_usage(self.journal.folder).free < KEEP_FREE:
            return
        self.copied_at, team = now, self.team
        with contextlib.suppress(APIError):  # the next call says why
            on = await team.save("weights", "postlab-copy")
            self.copy = self.calls.mark(), on, team
            self.bring_soon()

    def bring_soon(self) -> None:
        if self.bringing is None or self.bringing.done():
            self.bringing = asyncio.create_task(self._bring_all())

    async def _bring_all(self) -> None:
        """Saved states first: once a copy is here, no call from before it is done again, so what
        that saved must be here too."""
        while (team := self.team) is not None:
            saved = next((s for s in self.states if not s.here and team.has(s.on)), None)
            if self.ended and (saved is None or saved.kind != "weights"):
                break  # the newest to sample from came as the result
            if self.copy is not None and self.copy[2] is not team:
                self.copy = None  # it moved since
            if saved is None and self.copy is None:
                break
            try:
                if time.monotonic() < self.slow_until:
                    self.copy = None
                    break
                if saved is not None:
                    await self._bring_saved(saved, team)
                else:
                    await self._bring_copy()
            except places.TooSlow:
                self.slow_until = time.monotonic() + SLOW_FOR_S
                if not self.ended:
                    self.journal.add(progress.CantMove(step=self.numbers.step))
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
        folder = self.folder_of(saved.kind, saved.name)
        await team.fetch_state(saved.on, folder)
        if any(s is saved for s in self.states):  # else a newer one has its name, and comes next
            saved.here, saved.size = folder, size_of(folder)
            self.keep()
        elif not any(s.path == saved.path for s in self.states):  # it was deleted meanwhile
            shutil.rmtree(folder, ignore_errors=True)

    async def _bring_copy(self) -> None:
        mark, on, team = self.copy
        folder = self.calls.folder / f"copy-{mark}"
        try:
            if not team.has(on):
                return
            await team.fetch_state(on, folder)
            if team is self.team and not self.ended:  # else it's of no use any more
                self.calls.copied(mark, folder)
        finally:
            self.copy = None

    @property
    def name(self) -> str:
        return self.script.name or self.id

    @property
    def is_quiet(self) -> bool:
        return not self.asking and (self.last is None or self.last.done())

    def is_quiet_now(self, _: Any = None) -> None:
        self.quiet_since = time.monotonic()

    def _team(self) -> Team:
        if self.ended:
            raise Refused(self.ended)
        if self.team is None:
            raise Refused("This run never started. See the error of the call that made it.")
        return self.team


class Runs:
    def __init__(
        self,
        find_place: FindPlace,
        jobs: Path,
        say: Say = lambda **_: None,
        find_helper: FindHelper | None = None,
    ):
        self.find_place, self.jobs, self.say = find_place, jobs, say
        self.find_helper, self._helping = find_helper, False
        self.recordings = Recordings(jobs.with_name("recordings"))
        self.scripts: dict[str, Script] = {}
        self.runs: dict[str, Run] = {}
        self.going: dict[str, Run] = {}  # each has a Mac, or waits for one
        self.saved: dict[str, Saved] = {}
        self.samplers: dict[str, Sampler] = {}
        self._answers: OrderedDict[str, tuple[Run | Sampler, asyncio.Task]] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()  # runs that end, and Macs that runs left
        self.rooms_gb: Callable[[], Awaitable[list[float]]] = _no_macs
        self._longest: dict[str, int] = {}  # by model
        self.rooms_gb: Callable[[], Awaitable[list[float]]] = _no_macs
        self._longest: dict[str, int] = {}  # by model
        self._one_asks = asyncio.Lock()
        self._picking = asyncio.Lock()  # one run at a time, so that no two get the same Mac
        self.stopped: set[str] = set()  # attempts of recipes: they try again by themselves
        self.coming: dict[str, tuple[Journal, int | None]] = {}  # by ``training_run_id``
        for folder in jobs.glob("*/moving-*"):  # PostLab ended without a word
            shutil.rmtree(folder, ignore_errors=True)
        self.shelf = Shelf(jobs.parent, self)
        for script_id, about in self.shelf.read("scripts"):
            self.shelf.scripts[script_id] = Script.kept(script_id, about)
        for run_id, about in self.shelf.read("runs"):
            script_id = run_id.rsplit(":", 2)[0]
            script = self.shelf.scripts.get(script_id) or Script(script_id, None, {}, before=True)
            run = self.runs[run_id] = Run.kept(run_id, script, about)
            run.keep_it = self.shelf.keep_run
            self.saved |= {s.path: s for s in run.states}
        self.shelf.tidy()

    @property
    def active(self) -> Run | None:
        """The newest that's going."""
        return next(reversed(self.going.values()), None)

    def script(
        self,
        name: str | None,
        metadata: dict[str, str] | None,
        pid: int | None = None,
        project: str | None = None,
    ) -> Script:
        script = Script("postlab-" + secrets.token_hex(6), name, metadata or {}, pid, project)
        self.scripts[script.id] = script
        self.shelf.keep_script(script)
        return script

    def run(self, run_id: str) -> Run:
        if run_id not in self.runs:
            raise Refused(f"PostLab doesn't know the run {run_id!r}. Was it restarted?")
        self.runs[run_id].script.is_there()
        return self.runs[run_id]

    def of_process(self, pid: int) -> Run:
        """The newest that's going."""
        run = next((r for r in reversed(self.going.values()) if r.script.pid == pid), None)
        if run is None:
            raise Refused("No run of this script is going now.")
        return run

    def script_of(self, script_id: str) -> Script:
        if script_id not in self.scripts:
            raise Refused("PostLab was restarted. Make a new ServiceClient.")
        self.scripts[script_id].is_there()
        return self.scripts[script_id]

    def create(
        self,
        script_id: str,
        number: int,
        base_model: str,
        lora: dict[str, Any],
        metadata: dict[str, str] | None,
    ) -> Run:
        """``number`` is the SDK's: the same one twice is the same call."""
        try:
            models.file_for(base_model)
        except ValueError as e:
            raise Refused(str(e)) from None
        if lora.get("seed") is None:
            lora = {**lora, "seed": secrets.randbits(31)}
        run = Run(self.script_of(script_id), number, base_model, lora, metadata)
        run.move, run.keep_it = self.move, self.shelf.keep_run
        return self.runs.setdefault(run.id, run)

    def state(self, path: str) -> Saved:
        path = path.replace("postlab://", "tinker://", 1)  # as our own recipes write it
        if path not in self.saved:
            raise Refused(f"PostLab has no saved state {path}. {KEPT}")
        return self.saved[path]

    def save(
        self,
        run: Run,
        number: int,
        kind: Literal["weights", "sampler_weights"],
        name: str,
        overwrite: bool,
        metadata: dict[str, str] | None,
        ttl_s: int | None = None,
    ) -> str:
        check_name(name)
        saved = Saved(run, kind, name, metadata, expires=until(ttl_s))
        if saved.path in self.saved and not overwrite and not self.asked(run, number):
            raise Refused(
                f"This run already has a saved state {name!r}. overwrite=True replaces it."
            )
        self.saved.setdefault(saved.path, saved)

        async def work():
            await run.save(saved)
            self.saved[saved.path] = saved
            return {"type": SAVED[kind], "path": saved.path}

        return self.later(run, number, work)

    def sampler(self, script_id: str, number: int, **what: Any) -> Sampler:
        sampler = Sampler(f"{script_id}:sample:{number}", self.script_of(script_id), **what)
        return self.samplers.setdefault(sampler.id, sampler)

    # A recipe's run that is getting ready: its libraries, and your data. It takes some seconds, and
    # people should see at once that it's there.

    def announce(self, run_id: str, name: str, base_model: str, pid: int | None) -> None:
        if run_id not in self.coming:
            journal = Journal(self.jobs, self.say, run_id, name=name, base_model=base_model)
            self.coming[run_id] = journal, pid

    def not_coming(self, run_id: str, how: progress.Cancelled | progress.Error) -> None:
        """It ended before it asked for a Mac."""
        journal, _ = self.coming.pop(run_id, (None, None))
        if journal is not None:
            journal.add(how)
            journal.close()

    async def start(
        self, run: Run, saved: Saved | None = None, with_optimizer: bool = False
    ) -> None:
        if saved is not None:
            run.line, run.origin = saved.run.line, (saved, with_optimizer)
        for before in list(self.going.values()):
            if before.script.is_same_run(run.script):
                await self.finish(before, progress.Done(why=CARRIED_ON), goes_on=True)
        if run.script.metadata.get("attempt") in self.stopped:
            raise Refused(STOPPED)
        self.going[run.id] = run
        if self.find_helper is not None and not self._helping:
            self._helping = True
            self._soon(self._help_out())
        async with run.order:
            await self._whole(run, self._start(run))

    async def _whole(self, run: Run, work: Coroutine[Any, Any, None]) -> None:
        """Not stopped halfway: the Mac would go on loading the model, for nobody."""
        run.starting = asyncio.create_task(work)
        await asyncio.shield(run.starting)

    async def _start(self, run: Run) -> None:
        announced, _ = self.coming.pop(run.script.metadata.get("training_run_id"), (None, None))
        if announced is not None:
            announced.close()  # the next one goes on in its folder
        run.journal = Journal(
            self.jobs,
            self.say,
            run.script.metadata.get("training_run_id"),
            name=run.script.name,
            base_model=run.base_model,
            rank=run.lora.get("rank"),
            seed=run.lora.get("seed"),
            run_id=run.id,
            from_state=run.origin[0].path if run.origin else None,
            only_asks=run.script.only_asks,
        )
        about = {k: whole(run.script.metadata.get(k)) for k in ("step", "steps", "examples")}
        run.home = run.journal.folder
        run.numbers = Numbers(run.journal, about["step"] or 0)
        run.calls = Keep(run.journal.folder / f"moving-{run.id.replace(':', '-')}")
        run.copied_at = time.monotonic()
        host, _ = await self._or_finish(run, self._settle(run))
        if run.script.only_asks and not run.team.writers:
            await self.finish(run, progress.Error(code="cant_write", message=CANT_WRITE))
            raise Refused(CANT_WRITE)
        run.keep()
        run.journal.add(
            progress.Started(
                job_id=run.journal.id, steps=about["steps"], examples=about["examples"], host=host
            )
        )
        run.journal.add(progress.Session(session_id=run.session_id))
        if run.journal.carried_on and (run.numbers.step or run.journal.steps):
            run.journal.add(progress.Resumed(from_step=run.numbers.step))

    async def move(self, run: Run, e: APIError | None) -> None:
        """Its Mac is gone, or lent (None). The caller has ``run.order``."""
        await self._whole(run, self._move(run, e))

    async def _move(self, run: Run, e: APIError | None) -> None:
        run.lent = False
        if e is not None:
            why = NO_LONGER_THERE if e.code == "session_not_found" else e.message
            if e.code in NOT_THERE_AGAIN:
                run.not_there |= dict.fromkeys(run.team.to_blame, why)
            run.journal.add(progress.Waiting(reason="moving", why=why))
            self._leave(run)
        host, again = await self._or_finish(run, self._settle(run, moves=True))
        run.journal.add(progress.Moved(step=run.numbers.step, again=again, host=host))
        run.journal.add(progress.Session(session_id=run.session_id))
        run.keep()
        run.bring_soon()

    async def _or_finish(self, run: Run, work: Awaitable[Any]) -> Any:
        try:
            return await work
        except (Refused, APIError) as e:
            if run.ended is None:  # else it was stopped meanwhile: ``finish`` waits for us
                code, message = (
                    (e.code, e.message) if isinstance(e, APIError) else ("no_mac", str(e))
                )
                await self.finish(run, progress.Error(code=code, message=message))
            raise

    async def _settle(self, run: Run, moves: bool = False) -> tuple[progress.HostSummary, int]:
        """Gets the run a Mac, and brings it to where it was. Returns the steps done again."""
        if not run.calls.whole:
            raise Refused(FULL)
        began, refused, tried = time.monotonic(), None, {}
        while run.ended is None:
            try:
                team = await self._pick(run, refused, tried)
            except Refused as e:
                # Once it waits, it's no reason to give up that every Mac is offline for a moment.
                waits = moves or run.waits_for is not None or isinstance(e, NoMacNow)
                if not waits or time.monotonic() - began > WAIT_AT_MOST_S:
                    raise
                refused, tried = None, {}
                await self._wait(
                    run, str(e), getattr(e, "reason", "no_mac"), getattr(e, "wait_s", None)
                )
                continue
            first = team.hands[0].place
            run.journal.about(host_name=first.name, host_id=first.id)
            try:
                info = await first.info()
                await run.begin(team)
                team.be_patient(SAME_MAC_S)
                again = await run.do_again()
            except (APIError, Refused) as e:
                self._leave(run, team)
                code = getattr(e, "code", None)
                if code not in SAID_NO | LOST and not (moves and code == "gpu_failed"):
                    raise
                who = team.to_blame or [first.id]
                refused = code
                tried |= dict.fromkeys(who, e.message)
                if code in NOT_THERE_AGAIN | TOO_SMALL:
                    run.not_there |= dict.fromkeys(who, e.message)
                continue
            if run.ended is None:
                run.waits_for = None
                run.numbers.clock.start(team.worked)
                return progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb), again
        raise Refused(run.ended)

    async def _pick(self, run: Run, refused: str | None, tried: dict[str, str]) -> Team:
        only = None
        if run.origin is not None and run.calls.copy is None and run.origin[0].here is None:
            only = next((mac for mac in reversed(run.origin[0].on) if not is_team(mac)), None)
        async with self._picking:
            found = await self.find_place(run, only, refused)
            hands = found if isinstance(found, list) else [Hand(found)]
            team = Team(hands, lambda hand: self._gone(run, hand))
            macs = [hand.id for hand in team.hands]
            never = next((run.not_there[mac] for mac in macs if mac in run.not_there), run.ended)
            if never or any(mac in tried for mac in macs):
                await team.close()
                if never:
                    raise Refused(never)
                raise NoMacNow(next(tried[mac] for mac in macs if mac in tried))
            run.macs = macs
            return team

    def taken(self, run: Run) -> list[str]:
        """Macs that other runs of this user have."""
        return [mac for r in self.going.values() if r is not run for mac in r.macs]

    def _leave(self, run: Run, team: Team | None = None) -> None:
        """Whenever those Macs can be reached again, they're told that they're free."""
        team = team or run.team
        run.team, run.macs, run.session_id = None, [], ""
        for hand in team.hands if team is not None else []:
            if helper := run.helpers.get(hand.id):
                helper.hand = None if helper.why_gone else _anew(hand)
            else:
                self._free(hand)

    def _gone(self, run: Run, hand: Hand) -> None:
        """The others train the run without it."""
        if helper := run.helpers.get(hand.id):
            helper.why_gone = helper.why_gone or hand.lost.code
            return
        self._free(hand)
        own = [h for h in run.team.hands if h.id not in run.helpers]
        for other in run.team.hands:
            if run.team.cover(own):
                break
            if other in own or run.team.cover_more(own, other) == 0:
                continue
            # From now on the run is there, and nobody else's takes its place.
            helper = run.helpers.pop(other.id)
            run.answers and run.answers.leave(helper.writer)
            self._soon(helper.stays())
            own.append(other)
        first, macs = run.team.hands[0], [h.id for h in own]
        if set(macs) - {*run.macs}:
            self._soon(self._said(run, own[-1], hand.lost.message))
        run.macs, run.session_id = macs, first.session_id
        run.journal.about(host_name=first.place.name, host_id=first.id)

    async def _said(self, run: Run, first: Hand, why: str) -> None:
        """The run never stopped, but its page tells where it is now."""
        step = run.numbers.step
        with contextlib.suppress(APIError):
            info = await first.place.info()
            if run.ended is None and first.id in run.macs:
                run.journal.add(progress.Waiting(reason="moving", why=why))
                host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
                run.journal.add(progress.Moved(step=step, again=0, host=host))

    def _free(self, hand: Hand) -> None:
        async def tell() -> None:
            hand.place.patience_s = LEFT_FOR_S
            if hand.session_id:
                with contextlib.suppress(APIError):
                    await hand.place.end(hand.session_id)
            await hand.place.close()

        self._soon(tell())

    async def _wait(self, run: Run, why: str, reason: str, wait_s: float | None = None) -> None:
        """For a Mac: until it's worth asking again."""
        if wait_s is None and await self._make_room(run):
            return
        waits = [r for r in self.going.values() if r.waits_for is not None or r is run]
        waits.sort(key=lambda r: -models.need_gb(r.base_model))
        if why != run.waits_for:
            run.waits_for = why
            run.journal.add(progress.Waiting(reason=reason, why=why))
        with contextlib.suppress(TimeoutError):
            # The one that needs the most memory asks first.
            async with asyncio.timeout(wait_s or WAIT_S + 0.02 * waits.index(run)):
                await run.ending.wait()

    async def _make_room(self, run: Run) -> bool:
        """Another run may be over without having said so. Or it's one that this script doesn't use
        now: a script that needs two would otherwise wait forever with one Mac."""
        others = [r for r in self.going.values() if r is not run and r.ended is None]
        for other in others:
            if (why := other.script.why_over()) or other.script.silent_for() > GONE_S:
                await self.finish(other, other.script.end(why or "The script went silent."))
                return True
            if other.script.only_asks and other.is_quiet and _quiet_for(other) > QUIET_S:
                await self.finish(other, progress.Done(why=GAVE_WAY))
                return True
        for other in sorted(others, key=lambda r: r.quiet_since):
            same = (
                run.script.only_asks
                or other.script is run.script
                or (other.script.pid is not None and other.script.pid == run.script.pid)
            )
            goes_on = run.origin is not None and run.origin[0].run is other
            quiet = _quiet_for(other) > (0 if goes_on else QUIET_S)
            if same and quiet and await self._lend(other):
                return True
        return False

    async def _lend(self, run: Run) -> bool:
        if not run.is_quiet or run.team is None or run.order.locked():
            return False
        async with run.order:
            if any(run.calls.since()):
                await run.copy_now()
                if run.bringing is not None:
                    await asyncio.wait([run.bringing])
            if run.team is None or run.ended:
                return False
            run.lent = True
            self._leave(run)
            run.journal.add(progress.Waiting(reason="lent", why=LENT))
            return True

    async def finish(
        self,
        run: Run,
        how: progress.Done | progress.Cancelled | progress.Error,
        goes_on: bool = False,
    ) -> None:
        """Ends a run: its calls get an answer, the Mac is free, and the result comes here.
        ``goes_on``: the next one is the same to the user, so nothing is said."""
        if run.ended is not None:
            await run.over.wait()
            return
        why = run.ended = how.message if isinstance(how, progress.Error) else how.why
        run.ending.set()
        for of, task in self._answers.values():
            if of is run or (isinstance(of, Sampler) and of.at is run and why != CARRIED_ON):
                task.cancel()
        if run.answers is not None:
            run.answers.close()
        for helper in list(run.helpers.values()):
            self._let_go(run, helper)
        me = asyncio.current_task()
        if run.starting is not None and run.starting is not me:
            await asyncio.gather(run.starting, return_exceptions=True)
        try:
            if run.team is not None:
                run.team.be_patient(RETRY_BUDGET_S)
                await run.team.end()  # one that's gone already frees itself soon
        finally:
            self.going.pop(run.id, None)
            run.over.set()
        if why != CARRIED_ON:
            how = await self._bring(run, how)
        if isinstance(how, progress.Done):
            how.first_loss, how.final_loss = run.numbers.first, run.numbers.last
            how.session_id = run.session_id or None
        elif isinstance(how, progress.Cancelled):
            how.step = run.numbers.step
        if goes_on and run.script.metadata["attempt"] in self.stopped:  # just now
            how, goes_on = progress.Cancelled(step=run.numbers.step, why=STOPPED), False
        if not goes_on:
            run.numbers.checked()
            if run.script.only_asks:
                run.numbers.written()
            run.journal.add(how)
        run.journal.close()
        run.calls.close()
        run.keep()
        if not any(r.script is run.script for r in self.going.values()):
            self.recordings.forget(run.script.id)
        self._soon(self._last_states(run))

    async def _last_states(self, run: Run) -> None:
        """Those that aren't here yet. The Mac keeps them for a day, and has its next job."""
        try:
            if run.bringing is not None:
                await asyncio.wait([run.bringing])
            run.bring_soon()
            await run.bringing
        finally:
            run.bringing.cancel()
            if run.team is not None:
                await run.team.close()

    async def _bring(self, run: Run, how: Any) -> Any:
        """The newest named weights to sample from, onto this Mac."""
        newest = next((s for s in reversed(run.states) if s.kind == "sampler_weights"), None)
        if newest is None:
            return how
        folder, team = run.journal.folder, run.team
        try:
            if newest.here is not None:
                event = await asyncio.to_thread(places.adapter_of, newest.here, folder)
            elif team is not None and team.has(newest.on):
                event = await team.bring(newest.on, folder, run.journal.add)
            else:
                raise OSError("The Mac that had it is gone.")
        except (APIError, OSError, ValueError) as e:
            if not isinstance(how, progress.Done):
                return how
            why = f"The run is over, but its result couldn't be copied to this Mac: {in_short(e)}"
            return progress.Error(code="not_copied", message=why)
        run.journal.add(event)
        if isinstance(how, progress.Done):
            how.sampler_path = newest.on.get(team.hands[0].id) if team is not None else None
        return how

    def soon(self, work: Coroutine[Any, Any, None]) -> asyncio.Task:
        return self._soon(work)

    def _soon(self, work: Coroutine[Any, Any, None]) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def finish_soon(self, run: Run, how: Any) -> asyncio.Task:
        task = self._soon(self.finish(run, how))
        task.set_name("finish")
        return task

    def stop(self, journal_id: str) -> None:
        for run in list(self.going.values()):
            if run.journal is not None and run.journal.id == journal_id:
                if attempt := run.script.metadata.get("attempt"):
                    self.stopped.add(attempt)
                self.finish_soon(run, progress.Cancelled(step=0, why=STOPPED))
        for run_id, (journal, pid) in list(self.coming.items()):
            if journal.id == journal_id:
                self.not_coming(run_id, progress.Cancelled(step=0, why=STOPPED))
                if pid is not None:
                    with contextlib.suppress(OSError):
                        os.kill(pid, signal.SIGTERM)

    async def watch(self) -> None:
        """Ends runs whose script is no longer there, and deletes states whose time is over."""
        while True:
            await asyncio.sleep(1)
            self.shelf.tidy()
            for run in list(self.going.values()):
                if run.script.only_asks and not run.is_quiet:
                    run.script.is_there()
                if run.ended is None and (why := run.script.why_over()):
                    self.finish_soon(run, run.script.end(why))
            for run_id, (_, pid) in list(self.coming.items()):
                if pid is not None and not alive(pid):
                    self.not_coming(run_id, progress.Error(code="cut_off", message=CUT_OFF))

    async def close(self) -> None:
        """PostLab is quitting."""
        for run_id in list(self.coming):
            self.not_coming(run_id, progress.Cancelled(step=0, why="PostLab was quit."))
        for run in list(self.going.values()):
            if run.ended is None:
                self.finish_soon(run, progress.Cancelled(step=0, why="PostLab was quit."))
        ends = [task for task in self._tasks if task.get_name() == "finish"]
        await asyncio.gather(*ends, return_exceptions=True)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # Other Macs that help with a run

    async def _help_out(self) -> None:
        """Idle Macs go to the run that has the most left to write, one after another."""
        while True:
            await asyncio.sleep(HELP_EVERY_S)
            for run in self.going.values():
                for mac, helper in list(run.helpers.items()):
                    if helper.why_gone and helper.why_gone != MOVES:
                        ever = helper.why_gone in NOT_THERE_AGAIN | TOO_SMALL
                        after = float("inf") if ever else time.monotonic() + NO_HELP_FOR_S
                        run.no_help[mac] = after
                    trains = run.team is not None and helper.hand in run.team.hands
                    if helper.why_gone or not (trains or helper.may_train or helper.is_of_use):
                        self._let_go(run, helper)
            while (run := self._most_to_write()) is not None and await self._get_help(run):
                pass
            while (run := self._most_to_train()) is not None and await self._get_help(run, True):
                pass

    def _most_to_write(self) -> Run | None:
        def for_each(run: Run) -> float:
            """How long all of them would write, with one more."""
            coming = [
                h
                for h in run.helpers.values()
                if h.layers is None and h.writer not in run.answers.writers
            ]
            there = len(run.answers.writers)
            return run.answers.left_s() * there / (there + len(coming) + 1)

        runs = [r for r in self.going.values() if r.answers is not None and r.ended is None]
        most = max(runs, key=for_each, default=None)
        return most if most is not None and for_each(most) >= HELP_FROM_S else None

    def _most_to_train(self) -> Run | None:
        """The one with the longest steps, if another Mac would make them faster."""
        if any(r.waits_for for r in self.going.values()):
            return None
        runs = [r for r in self.going.values() if r.team is not None and r.ended is None]
        for run in sorted(runs, key=lambda r: -r.team.last.computing):
            if run.sharing.wants_another(run.team, self._coming(run), run.steps_left):
                return run
        return None

    @staticmethod
    def _coming(run: Run) -> list[Hand]:
        """Macs that will probably take part soon."""
        some = [h for h in run.helpers.values() if h.may_train and not h.why_gone]
        hands = [h.hand or Hand(h.place, h.layers) for h in some]
        return [hand for hand in hands if hand not in run.team.hands]

    async def _get_help(self, run: Run, to_train: bool = False) -> bool:
        now = time.monotonic()
        no = {mac for mac, until in run.no_help.items() if until > now} | run.sharing.no_use()
        for other in self.going.values():
            no |= {*other.macs, *other.helpers}
        place = await self.find_helper(run, sorted(no), to_train)
        if place is None:
            return False
        if run.ended or place.id in no:
            await place.close()
            return False
        layers = None
        if to_train and run.team is not None:
            coming, count = self._coming(run), run.team.count
            layers = run.sharing.layers_for(run.team, coming, run.steps_left, place)
            if layers is None:
                run.sharing.not_soon(place.id, TOO_SOON_S)
                await place.close()
                return True  # another one may be faster, or have more room
            layers = None if layers == (0, count) else layers
        run.helpers[place.id] = helper = Helper(run, place, layers)
        self._soon(self._join(run, helper))
        return True

    async def _join(self, run: Run, helper: Helper) -> None:
        try:
            await helper.begin()
        except (APIError, RuntimeError) as e:  # the second: it was let go meanwhile
            helper.why_gone = getattr(e, "code", "closed")
            return
        if run.ended or run.helpers.get(helper.place.id) is not helper:
            await helper.end()
            return
        helper.writer.wrote_at = time.monotonic()
        if run.answers is not None and helper.layers is None:
            run.answers.join(helper.writer)

    def _let_go(self, run: Run, helper: Helper) -> None:
        run.helpers.pop(helper.place.id, None)
        if run.team is not None and helper.hand is not None:
            run.team.not_coming(helper.hand)
        if run.answers is not None:
            run.answers.leave(helper.writer)
        self._soon(helper.end()).set_name("finish")

    def _with(self, sampler: Sampler) -> Run | None:
        """A run whose Mac can answer: it has the same model."""
        saved = sampler.saved
        found = [
            r
            for r in self.going.values()
            if r.base_model == sampler.base_model
            and (saved is None or shape(r) == shape(saved.run))
            and (saved is None or saved.here or r is saved.run or saved.on.keys() & {*r.macs})
        ]
        # Best one that has a Mac, then the run it's from, then one of the same script.
        found.sort(
            key=lambda r: (
                r.team is not None,
                saved is not None and r is saved.run,
                r.script is sampler.script,
            )
        )
        return found[-1] if found else None

    async def not_too_long(self, base_model: str, tokens: int, what: str) -> None:
        """A text is refused, and never cut short. It must have room on every Mac that could have
        the run, now or later. They're only asked about when it's longer than any so far."""
        if tokens <= max(self._longest.get(base_model, 0), models.ANYWHERE):
            return
        limit = models.longest_everywhere(base_model, await self.rooms_gb())
        self._longest[base_model] = limit
        if tokens > limit:
            raise Refused(
                f"{what} is {tokens:,} tokens long. On the Macs online now, {base_model} takes "
                f"up to {limit:,}, and PostLab never cuts one short."
            )

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        await self.not_too_long(sampler.base_model, len(ask.prompt), "This prompt")
        async with self._one_asks:  # so that questions that come together get one Mac, not each one
            sampler.at = self._with(sampler) or await self._only_to_ask(sampler)
        if sampler.at.script.only_asks:
            sampler.at.script.is_there()
        return await sampler.at.sample(sampler, ask)

    async def _only_to_ask(self, sampler: Sampler) -> Run:
        """No run with this model is going, so one of your connections' idle Macs gets it, until
        nobody asks any more."""
        if sampler.gone:
            raise Refused(sampler.gone)
        like = sampler.saved.run if sampler.saved is not None else None
        if like is None:  # it'll probably be compared with what was trained from it
            of_it = [r for r in self.runs.values() if r.base_model == sampler.base_model]
            like = of_it[-1] if of_it else None
        lora = {**(like.lora if like is not None else {"rank": 32}), "seed": 0}
        what = sampler.saved.name if sampler.saved is not None else sampler.base_model
        script = Script("ask-" + secrets.token_hex(6), f"Asking {what}", {}, sampler.script.pid)
        script.only_asks = True
        run = Run(script, 0, sampler.base_model, lora)
        run.move = self.move
        starting = self._soon(self.start(run))
        starting.add_done_callback(lambda t: t.cancelled() or t.exception())  # ``finish`` said why
        await asyncio.sleep(0)  # from now on the run has its ``order``, and a question waits for it
        return run

    def asked(self, of: Run | Sampler, number: int | str) -> bool:
        return f"{of.id}:{number}" in self._answers

    def later(
        self, of: Run | Sampler, number: int | str, work: Callable[[], Coroutine[Any, Any, Any]]
    ) -> str:
        """Does ``work``, for a run after its earlier calls. The request id finds the answer."""
        request_id = f"{of.id}:{number}"
        if request_id not in self._answers:
            before = of.last if isinstance(of, Run) else None

            async def in_turn():
                if before is not None:
                    await asyncio.wait([before])
                return await work()

            task = asyncio.create_task(in_turn())
            self._answers[request_id] = (of, task)
            run = of if isinstance(of, Run) else self._with(of)
            if run is not None and run.numbers is not None:
                for_answers, clock = run is not of, run.numbers.clock
                clock.asked(for_answers)
                task.add_done_callback(lambda _: clock.answered(for_answers))
            if isinstance(of, Run):
                of.asked, of.last = now(), task
                task.add_done_callback(of.is_quiet_now)
            while (
                len(self._answers) > KEEP_ANSWERS and next(iter(self._answers.values()))[1].done()
            ):
                self._answers.popitem(last=False)
        return request_id

    def answer(self, request_id: str) -> asyncio.Task:
        if request_id not in self._answers:
            raise Refused("PostLab doesn't have this answer any more.")
        of, task = self._answers[request_id]
        of.script.is_there()
        return task

    def waits_for(self, request_id: str) -> str | None:
        """Why this answer takes long: its run has no Mac."""
        of, _ = self._answers[request_id]
        run = of if isinstance(of, Run) else of.at
        return run.waits_for if run is not None else None

    def why_cancelled(self, request_id: str) -> str:
        of, _ = self._answers[request_id]
        run = of if isinstance(of, Run) else of.at
        return (run.ended if run is not None else None) or "The run it sampled from has ended."


async def _no_macs() -> list[float]:
    return []


def _anew(hand: Hand) -> Hand:
    """For another team."""
    return Hand(hand.place, hand.loaded, hand.session_id, hand.room, hand.speed)


def _quiet_for(run: Run) -> float:
    return time.monotonic() - run.quiet_since


def shape(run: Run) -> tuple[Any, ...]:
    """A Mac can write with an adapter only if the run's own on it is made the same way."""
    parts = (run.lora.get(f"train_{part}", True) for part in ("mlp", "attn", "unembed"))
    return run.lora.get("rank", 32), *parts


def is_team(mac: str) -> bool:
    """Where a saved state is: in parts, which only that team can put together."""
    return mac.startswith("team-")


def whole(number: str | None) -> int | None:
    return int(number) if number and number.isdecimal() else None


def in_short(e: Exception) -> str:
    return getattr(e, "message", None) or getattr(e, "strerror", None) or str(e)
