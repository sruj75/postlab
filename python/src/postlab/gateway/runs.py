"""Runs: their Macs, the order of their calls, and how big batches are cut (SPEC-gateway). When a
run's Mac is gone, it goes on at another with the same numbers (SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import sys
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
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
from postlab.gateway.place import LORA_ALPHA, Place
from postlab.gateway.recordings import Recordings
from postlab.gateway.shown import Shown
from postlab.gateway.wire import KEPT, STOPPED, Refused

TOKENS_AT_ONCE = 512  # for a Mac whose PostLab is too old to say
HALF_A_BATCH = (
    "Only part of a batch was counted before a call failed, so the next step would train on the "
    "wrong thing. Start again from the last saved state."
)
RESTARTED = "PostLab was restarted, which ended this run."
CARRIED_ON = "This run was carried on from a saved state by a newer one."
NAME = re.compile(r"[\w.-]{1,64}")
KEEP_ANSWERS = 1000  # the SDK asks again for one it didn't get
LIVE_SAMPLERS = 8  # sampling clients made without a name: each is a file on the Mac
# The SDK says every 10 s that the script is there. In time.monotonic(), which stops while this
# Mac sleeps: that time doesn't count.
SILENT_S = 5 * 60.0  # then the run is over
GONE_S = 35.0  # the same, when another run waits for a Mac
KEPT_FOR_S = 24 * 3600  # saved states, by the engine
SAME_MAC_S = 120.0  # a closed lid or a change of Wi-Fi is usually over by then
WAIT_S = 2.0  # between two looks for a Mac
WAIT_AT_MOST_S = 24 * 3600.0
QUIET_S = 10.0  # then a run lends its Mac to another one of the same script
COPY_EVERY_S = 10 * 60.0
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
    "busy",
    "on_battery",
    "low_battery",
    "insufficient_memory",
    "unavailable",
    "unauthorized",
}
# After any of these the run can't go on there.
LOST = {
    "stopped_by_host",
    "not_connected",
    "on_battery",
    "low_battery",
    "session_not_found",
    "unavailable",
    "unauthorized",
}
NO_LONGER_THERE = (
    "The Mac no longer has this run in its memory. It frees it after 30 minutes without a call, "
    "or when PostLab is restarted there."
)
CUT_OFF = "The run's process on this Mac ended early."
# The run is gone from that Mac, or the Mac itself is. Its owner may have wanted that, so it isn't
# asked again.
NOT_THERE_AGAIN = {"stopped_by_host", "unauthorized", "not_connected"}
TOO_SMALL = {"insufficient_memory", "gpu_failed"}

SAVED = {"weights": "save_weights", "sampler_weights": "save_weights_for_sampler"}

# (run, the only Mac that will do or None, the last one's refusal or None) → a Mac, ``NoMacNow`` if
# one may get free, or ``Refused``
FindPlace = Callable[["Run", str | None, str | None], Awaitable[Place]]
# Not the Macs with these IDs. None: there's no other that's idle and fits.
FindHelper = Callable[["Run", list[str]], Awaitable[Place | None]]


class NoMacNow(Refused):
    """None that can take the run, but one may later."""


def groups(lengths: list[int], tokens_at_once: int) -> list[list[int]]:
    """Which examples go together. A group takes the room of its longest one times its size."""
    if len(lengths) * max(lengths) <= tokens_at_once:
        return [list(range(len(lengths)))]
    found: list[list[int]] = []
    for i in sorted(range(len(lengths)), key=lengths.__getitem__):
        if found and (len(found[-1]) + 1) * lengths[i] <= tokens_at_once:
            found[-1].append(i)
        else:
            found.append([i])
    return found


@dataclass
class Script:
    """What Tinker calls a session: one ``ServiceClient`` in the user's code."""

    id: str
    name: str | None
    metadata: dict[str, str]
    pid: int | None = None
    seen: float = field(default_factory=time.monotonic)

    def is_there(self) -> None:
        self.seen = time.monotonic()

    def silent_for(self) -> float:
        return time.monotonic() - self.seen

    def why_over(self) -> str | None:
        """None: as far as we know it's still running."""
        if self.pid is not None and not alive(self.pid):
            return "The script ended."
        if self.silent_for() > SILENT_S:
            return "The script went silent for 5 minutes."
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
    kind: Literal["weights", "sampler_weights"]
    name: str
    metadata: dict[str, str] | None
    on: dict[str, str] = field(default_factory=dict)  # Macs that have it: the engine's own path
    here: Path | None = None  # on this Mac, whole
    time: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def path(self) -> str:
        return f"tinker://{self.run.id}/{self.kind}/{self.name}"

    @property
    def there(self) -> bool:
        return bool(self.on or self.here)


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
        self.place: Place | None = None
        self.mac = ""  # the ID of the Mac that has it
        self.session_id = ""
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
        self.tokens_at_once = TOKENS_AT_ONCE
        self.broken: str | None = None  # why no more training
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
        self.copy: tuple[int, str, Place] | None = None  # made there, and not here yet
        self.slow_until = 0.0
        self.bringing: asyncio.Task | None = None
        # Writing
        self.answers: Answers | None = None  # once some are asked for
        self.helpers: dict[str, Helper] = {}  # other Macs that write for it, by their ID
        self.no_help: dict[str, float] = {}  # Macs that can't for now, and until when
        self._coming: dict[Sampler, asyncio.Task[Path]] = {}  # weights, on their way to this Mac
        # For its page
        self.loss = ""  # the one it learns with
        self.shown: Shown | None = None
        self._showing: asyncio.Task | None = None

    # On a Mac

    async def begin(self, place: Place) -> None:
        """A session there, with what the run had at its last copy, or began with."""
        brought = None
        if self.calls.copy is not None:
            brought = await place.send_state(self.calls.copy)
            made = await place.from_state(brought, True)
        elif self.origin is not None:
            made = await self._from_saved(place, *self.origin)
        else:
            req = types.CreateSessionRequest(
                base_model=models.file_for(self.base_model), lora_alpha=LORA_ALPHA, **self.lora
            )
            made = await place.create(req)
        self.place, self.session_id = place, made.session_id
        self.tokens_at_once = made.model_info.get("tokens_at_once", TOKENS_AT_ONCE)
        if brought is not None:
            await place.forget(brought)

    async def _from_saved(
        self, place: Place, saved: Saved, with_optimizer: bool
    ) -> types.CreateSessionResponse:
        while True:
            path = await self.path_of(saved, place)
            try:
                return await place.from_state(path, with_optimizer)
            except APIError as e:
                if e.code not in ("checkpoint_not_found", "session_not_found"):
                    raise
                del saved.on[place.id]  # and now from here, if it's here

    async def do_again(self) -> int:
        """Every call since that moment. Returns how many steps were among them."""
        steps, place = 0, self.place
        for kind, body in self.calls.since():
            if self.ended:
                raise Refused(self.ended)
            if kind == "train":
                ask = types.ForwardBackwardRequest.model_validate_json(body)
                await self._in_groups(place, ask, forward_only=False)
            elif kind == "step":
                await place.optim_step(self.session_id, types.AdamParams.model_validate_json(body))
                steps += 1
            else:
                b = json.loads(body)
                path = await place.save(self.session_id, b["kind"], b["name"])
                for one in (*self.states, *(s.saved for s in self.live)):
                    if (one.kind, one.name) == (b["kind"], b["name"]):
                        one.on[place.id] = path
        lost = [s for s in self.live if place.id not in s.saved.on and s.saved.here is None]
        for sampler in lost:
            sampler.gone = GONE_WITH_ITS_MAC
            self.live.remove(sampler)
        return steps

    async def path_of(self, saved: Saved, place: Place) -> str:
        """The engine's path there. A state it doesn't have is brought."""
        async with place.bringing:
            if place.id not in saved.on:
                if saved.here is None:
                    raise Refused(f"{place.name} no longer has {saved.path}. {KEPT}")
                saved.on[place.id] = await place.send_state(saved.here)
            return saved.on[place.id]

    async def _there(self, work: Callable[[Place], Awaitable[Any]]) -> Any:
        """Does it on the run's Mac, or on the next one if that's gone. The caller has ``order``."""
        while True:
            await self._awake()
            place = self._place()
            try:
                return await work(place)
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
        self.journal.write(
            f"states-{self.id.replace(':', '-')}.json",
            {
                "run_id": self.id,
                "line": self.line,
                "base_model": self.base_model,
                "lora": self.lora,
                "name": self.script.name,
                "metadata": self.metadata,
                "states": [
                    {
                        "kind": s.kind,
                        "name": s.name,
                        "metadata": s.metadata,
                        "on": s.on,
                        "here": s.here is not None,
                        "time": s.time.isoformat(),
                    }
                    for s in self.states
                ],
            },
        )

    @classmethod
    def kept(cls, file: Path) -> Run:
        d = json.loads(file.read_text())
        script_id, _, number = d["run_id"].rsplit(":", 2)
        script = Script(script_id, d["name"], {})
        run = cls(script, int(number), d["base_model"], d["lora"], d["metadata"])
        run.line, run.ended = d["line"], RESTARTED
        run.over.set()
        for s in d["states"]:
            here = run.folder_of(file.parent, s["kind"], s["name"])
            s["here"] = here if s["here"] and here.is_dir() else None
            s["time"] = datetime.fromisoformat(s["time"])
            if (datetime.now(UTC) - s["time"]).total_seconds() > KEPT_FOR_S:
                s["on"] = {}
            if s["on"] or s["here"]:
                run.states.append(Saved(run, **s))
        return run

    def folder_of(self, job: Path, kind: str, name: str) -> Path:
        return job / "states" / f"{self.id.replace(':', '-')}-{kind}-{name}"

    # What the script asks

    async def forward_backward(
        self, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        async with self.order:
            self._check_whole()
            out = await self._there(lambda place: self._in_groups(place, ask, forward_only))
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

    async def _in_groups(
        self, place: Place, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        """As many at once as the Mac has room for. Their gradients add up to those of the whole
        batch."""
        data = ask.data
        outputs: list[dict[str, types.TensorData]] = [{}] * len(data)
        metrics: dict[str, float] = {}
        lengths = [d.model_input.length for d in data]
        todo = groups(lengths, self.tokens_at_once)
        counted = False
        while todo:
            group = todo.pop(0)
            try:
                part = ask.model_copy(update={"data": [data[i] for i in group]})
                out = await place.forward_backward(self.session_id, part, forward_only)
            except APIError as e:
                if e.code == "gpu_failed" and len(group) > 1:  # nothing of it was counted
                    self.tokens_at_once = len(group) * max(lengths[i] for i in group) // 2
                    half = len(group) // 2
                    todo[:0] = [group[:half], group[half:]]
                    continue
                if counted and not forward_only and e.code not in LOST:
                    self.broken = HALF_A_BATCH
                raise
            counted = True
            for i, one in zip(group, out.loss_fn_outputs, strict=True):
                outputs[i] = one
            for name, value in out.metrics.items():
                # Sums, or means over the examples: the ending says which.
                share = len(group) / len(data) if name.endswith(":mean") else 1
                metrics[name] = metrics.get(name, 0.0) + value * share
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord", loss_fn_outputs=outputs, metrics=metrics
        )

    async def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        async with self.order:
            self._check_whole()
            out = await self._there(lambda place: place.optim_step(self.session_id, params))
            self.calls.add("step", params.model_dump_json().encode())
            self.unstepped = False
            self.numbers.stepped(params.learning_rate, self.place.worked)
            if time.monotonic() - self.copied_at >= COPY_EVERY_S:
                await self.copy_now()
            return out

    def _check_whole(self) -> None:
        if self.broken:  # the weights themselves are fine: they can still be saved and sampled
            raise Refused(self.broken)

    async def _save_there(self, saved: Saved) -> None:
        async def work(place: Place) -> None:
            saved.on = {place.id: await place.save(self.session_id, saved.kind, saved.name)}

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
        for helper in self.helpers.values():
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
        place = self._place()
        if (path := saved.on.get(place.id)) is None:
            raise Refused(f"{place.name} doesn't have these weights.")
        folder = self.calls.folder / f"{saved.name}-{len(self._coming)}"
        try:
            await place.fetch_state(path, folder)
        except (APIError, places.TooSlow) as e:
            raise Refused(f"The weights couldn't be brought here: {e}") from e
        if any(s.saved is saved for s in self.live):  # a named one comes here by itself
            saved.here = folder
        return folder

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        if self.answers is None:
            self.answers = Answers(lambda sampler: sampler.now, self._wrote)
            self.answers.join(Writer(self._write, self._drop))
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
        mac = helper.place.name if helper else self.place.name if self.place else ""
        one = self.numbers.wrote(mac, used, tokens, seconds)
        if helper is not None and helper.took_s:
            one.weights_s = round(helper.took_s, 1)
        self.numbers.show_written()

    async def _drop(self, name: str) -> float | None:
        return await self._place().not_needed(self.session_id, name)

    async def _write(
        self, sampler: Sampler, asks: list[types.Ask], name: str
    ) -> types.AnswersResponse:
        """On the Mac that trains the run."""
        while True:
            if self.place is None and not self.ended:
                async with self.order:  # it's moving
                    await self._awake()
            place = self._place()
            # Checked each time: new weights may have taken this one's file meanwhile.
            if sampler.gone:
                if sampler.newest and sampler.now is not sampler:
                    raise NotNow  # with the ones that are the newest by now
                raise Refused(sampler.gone)
            try:
                which = {"base_model": models.file_for(self.base_model)}
                if sampler.saved is not None:
                    which = {"model_path": await self.path_of(sampler.saved, place)}
                which |= {"session_id": self.session_id, "id": name}
                before = place.worked
                out = await place.answer(types.AnswersRequest(asks=asks, **which))
                if place.worked is not None:
                    self.numbers.clock.wrote(place.worked - (before or 0.0))
                return out
            except (APIError, RuntimeError) as e:  # the second: that way was closed meanwhile
                if self.ended:
                    raise
                if self.place is not place:
                    continue
                code = getattr(e, "code", None)
                if code == "checkpoint_not_found" and sampler.saved and sampler.saved.here:
                    sampler.saved.on.pop(place.id, None)
                    continue
                if code not in LOST:
                    raise
                async with self.order:  # the run's own calls notice by themselves
                    if self.place is place and not self.ended:
                        await self.move(self, e)

    # Copies, while the training goes on

    async def copy_now(self) -> None:
        """Only right after a step: a state leaves out gradients that no step has used."""
        now = time.monotonic()
        if self.unstepped or self.copy is not None or now < self.slow_until:
            return
        if shutil.disk_usage(self.journal.folder).free < KEEP_FREE:
            return
        self.copied_at, place = now, self.place
        with contextlib.suppress(APIError):  # the next call says why
            path = await place.save(self.session_id, "weights", "postlab-copy")
            self.copy = self.calls.mark(), path, place
            self.bring_soon()

    def bring_soon(self) -> None:
        if self.bringing is None or self.bringing.done():
            self.bringing = asyncio.create_task(self._bring_all())

    async def _bring_all(self) -> None:
        """Saved states first: once a copy is here, no call from before it is done again, so what
        that saved must be here too."""
        while (place := self.place) is not None:
            saved = next((s for s in self.states if not s.here and place.id in s.on), None)
            if self.ended and (saved is None or saved.kind != "weights"):
                break  # the newest to sample from came as the result
            if self.copy is not None and self.copy[2] is not place:
                self.copy = None  # it moved since
            if saved is None and self.copy is None:
                break
            try:
                if time.monotonic() < self.slow_until:
                    self.copy = None
                    break
                if saved is not None:
                    await self._bring_saved(saved, place)
                else:
                    await self._bring_copy()
            except places.TooSlow:
                self.slow_until = time.monotonic() + SLOW_FOR_S
                if not self.ended:
                    self.journal.add(progress.CantMove(step=self.numbers.step))
            except APIError as e:
                if saved is not None and e.code == "checkpoint_not_found":
                    saved.on.pop(place.id, None)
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

    async def _bring_saved(self, saved: Saved, place: Place) -> None:
        folder = self.folder_of(self.journal.folder, saved.kind, saved.name)
        await place.fetch_state(saved.on[place.id], folder)
        if any(s is saved for s in self.states):  # else a newer one has its name, and comes next
            saved.here = folder
            self.keep()

    async def _bring_copy(self) -> None:
        mark, path, place = self.copy
        folder = self.calls.folder / f"copy-{mark}"
        try:
            await place.fetch_state(path, folder)
            if place is self.place and not self.ended:  # else it's of no use any more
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

    def _place(self) -> Place:
        if self.ended:
            raise Refused(self.ended)
        if self.place is None:
            raise Refused("This run never started. See the error of the call that made it.")
        return self.place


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
        self._picking = asyncio.Lock()  # one run at a time, so that no two get the same Mac
        self.stopped: set[str] = set()  # attempts of recipes: they try again by themselves
        self.coming: dict[str, tuple[Journal, int | None]] = {}  # by ``training_run_id``
        for folder in jobs.glob("*/moving-*"):  # PostLab ended without a word
            shutil.rmtree(folder, ignore_errors=True)
        for file in jobs.glob("*/states-*.json"):
            with contextlib.suppress(ValueError, KeyError, TypeError):  # cut short: a full disk
                run = Run.kept(file)
                if run.states:
                    self.runs[run.id] = run
                    self.saved |= {s.path: s for s in run.states}

    @property
    def active(self) -> Run | None:
        """The newest that's going."""
        return next(reversed(self.going.values()), None)

    def script(
        self, name: str | None, metadata: dict[str, str] | None, pid: int | None = None
    ) -> Script:
        script = Script("postlab-" + secrets.token_hex(6), name, metadata or {}, pid)
        self.scripts[script.id] = script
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
        run.move = self.move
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
    ) -> str:
        if not NAME.fullmatch(name) or set(name) == {"."}:
            raise Refused("A name can have letters, digits, dots, - and _, and up to 64 of them.")
        saved = Saved(run, kind, name, metadata)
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
        )
        about = {k: whole(run.script.metadata.get(k)) for k in ("step", "steps", "examples")}
        run.numbers = Numbers(run.journal, about["step"] or 0)
        run.calls = Keep(run.journal.folder / f"moving-{run.id.replace(':', '-')}")
        run.copied_at = time.monotonic()
        host, _ = await self._or_finish(run, self._settle(run))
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
                run.not_there[run.mac] = why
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
                place = await self._pick(run, refused, tried)
            except Refused as e:
                waits = moves or isinstance(e, NoMacNow)
                if not waits or time.monotonic() - began > WAIT_AT_MOST_S:
                    raise
                refused, tried = None, {}
                await self._wait(run, str(e))
                continue
            run.journal.about(host_name=place.name, host_id=place.id)
            try:
                info = await place.info()
                await run.begin(place)
                place.patience_s = SAME_MAC_S
                again = await run.do_again()
            except (APIError, Refused) as e:
                self._leave(run, place)
                code = getattr(e, "code", None)
                if code not in SAID_NO | LOST and not (moves and code == "gpu_failed"):
                    raise
                refused, tried[place.id] = code, e.message
                if code in NOT_THERE_AGAIN | TOO_SMALL:
                    run.not_there[place.id] = e.message
                continue
            if run.ended is None:
                run.waits_for = None
                run.numbers.clock.start(place.worked)
                return progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb), again
        raise Refused(run.ended)

    async def _pick(self, run: Run, refused: str | None, tried: dict[str, str]) -> Place:
        only = None
        if run.origin is not None and run.calls.copy is None and run.origin[0].here is None:
            only = next(reversed(run.origin[0].on), None)
        async with self._picking:
            place = await self.find_place(run, only, refused)
            if run.ended or place.id in run.not_there or place.id in tried:
                await place.close()
                if run.ended or place.id in run.not_there:
                    raise Refused(run.ended or run.not_there[place.id])
                raise NoMacNow(tried[place.id])
            run.mac = place.id
            return place

    def taken(self, run: Run) -> list[str]:
        """Macs that other runs of this user have."""
        return [r.mac for r in self.going.values() if r is not run and r.mac]

    def _leave(self, run: Run, place: Place | None = None) -> None:
        """Whenever that Mac can be reached again, it's told that it's free."""
        place, session_id = place or run.place, run.session_id
        run.place, run.mac, run.session_id = None, "", ""

        async def free() -> None:
            place.patience_s = LEFT_FOR_S
            if session_id:
                with contextlib.suppress(APIError):
                    await place.end(session_id)
            await place.close()

        if place is not None:
            self._soon(free())

    async def _wait(self, run: Run, why: str) -> None:
        """For a Mac: until it's worth asking again."""
        if await self._make_room(run):
            return
        waits = [r for r in self.going.values() if r.waits_for is not None or r is run]
        waits.sort(key=lambda r: -models.need_gb(r.base_model))
        if why != run.waits_for:
            run.waits_for = why
            run.journal.add(progress.Waiting(reason="no_mac", why=why))
        with contextlib.suppress(TimeoutError):
            # The one that needs the most memory asks first.
            async with asyncio.timeout(WAIT_S + 0.02 * waits.index(run)):
                await run.ending.wait()

    async def _make_room(self, run: Run) -> bool:
        """Another run may be over without having said so. Or it's one that this script doesn't use
        now: a script that needs two would otherwise wait forever with one Mac."""
        others = [r for r in self.going.values() if r is not run and r.ended is None]
        for other in others:
            if (why := other.script.why_over()) or other.script.silent_for() > GONE_S:
                await self.finish(other, other.script.end(why or "The script went silent."))
                return True
        for other in sorted(others, key=lambda r: r.quiet_since):
            same = other.script is run.script or (
                other.script.pid is not None and other.script.pid == run.script.pid
            )
            goes_on = run.origin is not None and run.origin[0].run is other
            quiet = time.monotonic() - other.quiet_since > (0 if goes_on else QUIET_S)
            if same and quiet and await self._lend(other):
                return True
        return False

    async def _lend(self, run: Run) -> bool:
        if not run.is_quiet or run.place is None or run.order.locked():
            return False
        async with run.order:
            if any(run.calls.since()):
                await run.copy_now()
                if run.bringing is not None:
                    await asyncio.wait([run.bringing])
            if run.place is None or run.ended:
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
            if run.place is not None:
                run.place.patience_s = RETRY_BUDGET_S
                with contextlib.suppress(APIError):  # it's gone already, or frees itself soon
                    await run.place.end(run.session_id)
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
        run.numbers.written()
        if not goes_on:
            run.numbers.checked()
            run.journal.add(how)
        run.journal.close()
        run.calls.close()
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
            if run.place is not None:
                await run.place.close()

    async def _bring(self, run: Run, how: Any) -> Any:
        """The newest named weights to sample from, onto this Mac."""
        newest = next((s for s in reversed(run.states) if s.kind == "sampler_weights"), None)
        if newest is None:
            return how
        folder, on_mac = run.journal.folder, newest.on.get(run.mac)
        try:
            if newest.here is not None:
                event = await asyncio.to_thread(places.adapter_of, newest.here, folder)
            elif on_mac is not None:
                event = await run.place.bring(on_mac, folder, run.journal.add)
            else:
                raise OSError("The Mac that had it is gone.")
        except (APIError, OSError, ValueError) as e:
            if not isinstance(how, progress.Done):
                return how
            why = f"The run is over, but its result couldn't be copied to this Mac: {in_short(e)}"
            return progress.Error(code="not_copied", message=why)
        run.journal.add(event)
        if isinstance(how, progress.Done):
            how.sampler_path = on_mac
        return how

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
        """Ends runs whose script is no longer there."""
        while True:
            await asyncio.sleep(1)
            for run in list(self.going.values()):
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

    # Other Macs that write answers for a run

    async def _help_out(self) -> None:
        """Idle Macs go to the run that has the most left to write, one after another."""
        while True:
            await asyncio.sleep(HELP_EVERY_S)
            for run in self.going.values():
                for mac, helper in list(run.helpers.items()):
                    if helper.why_gone:
                        ever = helper.why_gone in NOT_THERE_AGAIN | TOO_SMALL
                        after = float("inf") if ever else time.monotonic() + NO_HELP_FOR_S
                        run.no_help[mac] = after
                    if helper.why_gone or not helper.is_of_use:
                        self._let_go(run, helper)
            while (run := self._most_to_write()) is not None and await self._get_help(run):
                pass

    def _most_to_write(self) -> Run | None:
        def for_each(run: Run) -> float:
            """How long all of them would write, with one more."""
            coming = [h for h in run.helpers.values() if h.writer not in run.answers.writers]
            there = len(run.answers.writers)
            return run.answers.left_s() * there / (there + len(coming) + 1)

        runs = [r for r in self.going.values() if r.answers is not None and r.ended is None]
        most = max(runs, key=for_each, default=None)
        return most if most is not None and for_each(most) >= HELP_FROM_S else None

    async def _get_help(self, run: Run) -> bool:
        now = time.monotonic()
        no = {mac for mac, until in run.no_help.items() if until > now}
        for other in self.going.values():
            no |= {other.mac, *other.helpers} - {""}
        place = await self.find_helper(run, sorted(no))
        if place is None:
            return False
        if run.ended or place.id in no:
            await place.close()
            return False
        run.helpers[place.id] = helper = Helper(run, place)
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
        run.answers.join(helper.writer)

    def _let_go(self, run: Run, helper: Helper) -> None:
        run.helpers.pop(helper.place.id, None)
        run.answers.leave(helper.writer)
        self._soon(helper.end()).set_name("finish")

    def _with(self, sampler: Sampler) -> Run | None:
        """A run whose Mac can answer: it has the same model."""
        saved = sampler.saved
        found = [
            r
            for r in self.going.values()
            if r.base_model == sampler.base_model
            and (saved is None or saved.here or r is saved.run or r.mac in saved.on)
        ]
        # Best one that has a Mac, then the run it's from, then one of the same script.
        found.sort(
            key=lambda r: (
                r.place is not None,
                saved is not None and r is saved.run,
                r.script is sampler.script,
            )
        )
        return found[-1] if found else None

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        sampler.at = self._with(sampler)
        if sampler.at is None:
            raise Refused(
                f"{sampler.base_model} can only be asked while a run with it is going, for now."
            )
        if self.find_helper is not None and not self._helping:
            self._helping = True
            self._soon(self._help_out())
        return await sampler.at.sample(sampler, ask)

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
                of.last = task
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


def whole(number: str | None) -> int | None:
    return int(number) if number and number.isdecimal() else None


def in_short(e: Exception) -> str:
    return getattr(e, "message", None) or getattr(e, "strerror", None) or str(e)
