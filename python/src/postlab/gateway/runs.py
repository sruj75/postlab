"""A run: its Mac, the order of its calls, and how big batches are cut (SPEC-gateway)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import signal
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from postlab import _types as types
from postlab import models, progress
from postlab._client import APIError
from postlab._parent import alive
from postlab.gateway.journal import Journal, Numbers, Say
from postlab.gateway.place import Place
from postlab.gateway.wire import KEPT, STOPPED, Refused

LORA_ALPHA = 32  # Tinker's, at every rank
TOKENS_AT_ONCE = 512  # for a Mac whose PostLab is too old to say
HALF_A_BATCH = (
    "Only part of a batch was counted before a call failed, so the next step would train on the "
    "wrong thing. Start again from the last saved state."
)
RESTARTED = "PostLab was restarted, which ended this run."
CARRIED_ON = "This run was carried on from a saved state by a newer one."
LIVE_SAMPLERS = 8  # sampling clients made without a name: each is a file on the Mac
MAX_NEW_TOKENS = 1024  # the engine's MAX_TOKENS
SAMPLED_AT_ONCE = 2048  # tokens written in one call, so none takes many minutes
NAME = re.compile(r"[\w.-]{1,64}")
KEEP_ANSWERS = 1000  # the SDK asks again for one it didn't get
# The SDK says every 10 s that the script is there. In time.monotonic(), which stops while this
# Mac sleeps: that time doesn't count.
SILENT_S = 5 * 60.0  # then the run is over
GONE_S = 35.0  # the same, when a new run asks for the Mac
ENDING_S = 60.0  # how long a new run waits for the last one to leave its Mac
KEPT_FOR_S = 24 * 3600  # saved states, by the engine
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
# After any of these the run can't go on.
LOST = {
    "stopped_by_host",
    "on_battery",
    "low_battery",
    "session_not_found",
    "unavailable",
    "unauthorized",
}
CANT_REACH = {"unavailable", "unauthorized"}
NO_LONGER_THERE = (
    "The Mac no longer has this run in its memory. It frees it after 30 minutes without a call, "
    "or when PostLab is restarted there."
)
CUT_OFF = "The run's process on this Mac ended early."
FROM_THE_LAST = " Your script can start again from the last saved state."

SAVED = {"weights": "save_weights", "sampler_weights": "save_weights_for_sampler"}

# (run, the only Mac that will do or None, the last one's refusal or None) → a Mac, or ``Refused``
FindPlace = Callable[["Run", str | None, str | None], Awaitable[Place]]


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


@dataclass
class Saved:
    """A state on the Mac that trained it. ``kind`` is Tinker's word in the path."""

    run: Run
    kind: Literal["weights", "sampler_weights"]
    name: str
    metadata: dict[str, str] | None
    on_mac: str = ""  # the engine's own path
    time: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def path(self) -> str:
        return f"tinker://{self.run.id}/{self.kind}/{self.name}"


@dataclass
class Sampler:
    """What a ``SamplingClient`` asks: the model as it was saved, or untrained (``on_mac`` None)."""

    id: str
    script: Script
    base_model: str
    run: Run | None = None
    on_mac: str | None = None
    path: str | None = None
    gone: bool = False


class Run:
    """What Tinker calls a model: one adapter being trained, on one Mac."""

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
        self.mac = ""  # the ID of the Mac that has it, and its states
        self.session_id = ""
        self.journal: Journal | None = None
        self.numbers: Numbers | None = None
        self.states: list[Saved] = []
        self.starting: asyncio.Task | None = None
        self.over = asyncio.Event()  # the Mac is free again
        self.last: asyncio.Task | None = None
        self.line = self.id  # shared by all runs that go on from one another's states
        self.ended: str | None = None
        self.tokens_at_once = TOKENS_AT_ONCE
        self.broken: str | None = None  # why no more training
        self.live: deque[Sampler] = deque()
        self.lives = 0

    async def create(self, place: Place) -> None:
        req = types.CreateSessionRequest(
            base_model=models.file_for(self.base_model), lora_alpha=LORA_ALPHA, **self.lora
        )
        self._started(place, await place.create(req))

    async def carry_on(self, place: Place, saved: Saved, with_optimizer: bool) -> None:
        self._started(place, await place.from_state(saved.on_mac, with_optimizer))

    def _started(self, place: Place, made: types.CreateSessionResponse) -> None:
        self.place, self.mac, self.session_id = place, place.id, made.session_id
        self.tokens_at_once = made.model_info.get("tokens_at_once", TOKENS_AT_ONCE)

    def keep(self) -> None:
        """What a later PostLab needs to go on from this run's states: the Mac keeps them for a
        day, and nobody else knows where they are."""
        self.journal.write(
            f"states-{self.id.replace(':', '-')}.json",
            {
                "run_id": self.id,
                "line": self.line,
                "base_model": self.base_model,
                "lora": self.lora,
                "mac": self.mac,
                "name": self.script.name,
                "metadata": self.metadata,
                "states": [
                    {
                        "kind": s.kind,
                        "name": s.name,
                        "metadata": s.metadata,
                        "on_mac": s.on_mac,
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
        run.line, run.mac, run.ended = d["line"], d["mac"], RESTARTED
        run.over.set()
        for s in d["states"]:
            when = datetime.fromisoformat(s.pop("time"))
            run.states.append(Saved(run, time=when, **s))
        return run

    async def forward_backward(
        self, data: list[types.Datum], forward_only: bool
    ) -> types.ForwardBackwardOutput:
        """In groups the Mac has room for. Their gradients add up to those of the whole batch."""
        self._check_whole()
        place = self._place()
        outputs: list[dict[str, types.TensorData]] = [{}] * len(data)
        metrics: dict[str, float] = {}
        lengths = [d.model_input.length for d in data]
        todo = groups(lengths, self.tokens_at_once)
        counted = False
        while todo:
            group = todo.pop(0)
            try:
                out = await place.forward_backward(
                    self.session_id, [data[i] for i in group], forward_only
                )
            except APIError as e:
                if e.code == "gpu_failed" and len(group) > 1:  # nothing of it was counted
                    self.tokens_at_once = len(group) * max(lengths[i] for i in group) // 2
                    half = len(group) // 2
                    todo[:0] = [group[:half], group[half:]]
                    continue
                if counted and not forward_only:
                    self.broken = HALF_A_BATCH
                raise
            counted = True
            for i, one in zip(group, out.loss_fn_outputs, strict=True):
                outputs[i] = one
            for name, value in out.metrics.items():  # all are sums
                metrics[name] = metrics.get(name, 0.0) + value
        self.numbers.saw(data, metrics, forward_only)
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord", loss_fn_outputs=outputs, metrics=metrics
        )

    async def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        self._check_whole()
        place = self._place()
        out = await place.optim_step(self.session_id, params)
        self.numbers.stepped(params.learning_rate, place.worked)
        return out

    def _check_whole(self) -> None:
        if self.broken:  # the weights themselves are fine: they can still be saved and sampled
            raise Refused(self.broken)

    async def save(self, saved: Saved) -> None:
        place = self._place()
        saved.on_mac = await place.save(self.session_id, saved.kind, saved.name)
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

    async def save_live(self, sampler: Sampler) -> None:
        """Unnamed weights to sample from. Only the newest few stay on the Mac."""
        place = self._place()
        name = f"postlab-live-{self.lives % LIVE_SAMPLERS}"
        if len(self.live) == LIVE_SAMPLERS:
            self.live.popleft().gone = True
        sampler.on_mac = await place.save(self.session_id, "sampler_weights", name)
        self.lives += 1
        self.live.append(sampler)

    async def sample(
        self,
        sampler: Sampler,
        prompt: list[int],
        num_samples: int,
        params: types.SamplingParams,
        prompt_logprobs: bool,
    ) -> types.SampleResponse:
        place = self._place()
        most = params.max_tokens or MAX_NEW_TOKENS
        at_once = max(1, min(8, SAMPLED_AT_ONCE // most))
        found = types.SampleResponse(sequences=[])
        for start in range(0, num_samples, at_once):
            # Checked each time: new weights may have taken this one's file meanwhile.
            if sampler.gone:
                raise Refused(
                    f"This sampling client is too old. Of those made without a name, the newest "
                    f"{LIVE_SAMPLERS} work. Use save_weights_for_sampler(name) to keep one."
                )
            seed = None if params.seed is None else params.seed + start
            out = await place.sample(
                types.SampleRequest(
                    model_path=sampler.on_mac,
                    base_model=(
                        models.file_for(self.base_model) if sampler.on_mac is None else None
                    ),
                    prompt=types.ModelInput.from_ints(prompt),
                    num_samples=min(at_once, num_samples - start),
                    sampling_params=params.model_copy(update={"seed": seed}),
                    prompt_logprobs=prompt_logprobs and start == 0,
                )
            )
            found.sequences += out.sequences
            found.prompt_logprobs = found.prompt_logprobs or out.prompt_logprobs
        return found

    @property
    def name(self) -> str:
        return self.script.name or self.id

    def _place(self) -> Place:
        if self.ended:
            raise Refused(self.ended)
        if self.place is None:
            raise Refused("This run never started. See the error of the call that made it.")
        return self.place


class Runs:
    def __init__(self, find_place: FindPlace, jobs: Path, say: Say = lambda **_: None):
        self.find_place, self.jobs, self.say = find_place, jobs, say
        self.scripts: dict[str, Script] = {}
        self.runs: dict[str, Run] = {}
        self.active: Run | None = None  # the one that has a Mac
        self.saved: dict[str, Saved] = {}
        self.samplers: dict[str, Sampler] = {}
        self._answers: OrderedDict[str, tuple[Run | Sampler, asyncio.Task]] = OrderedDict()
        self._ends: set[asyncio.Task] = set()
        self.stopped: set[str] = set()  # attempts of recipes: they try again by themselves
        self.coming: dict[str, tuple[Journal, int | None]] = {}  # by ``training_run_id``
        for file in jobs.glob("*/states-*.json"):
            if time.time() - file.stat().st_mtime < KEPT_FOR_S:
                with contextlib.suppress(ValueError, KeyError, TypeError):  # cut short: a full disk
                    run = Run.kept(file)
                    self.runs[run.id] = run
                    self.saved |= {s.path: s for s in run.states}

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
        if run.id not in self.runs:
            self.runs[run.id] = run
        return self.runs[run.id]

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
        if self.active is None and run_id not in self.coming:  # else it's likely to be refused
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
            run.line = saved.run.line
        await self._make_room(run)
        if run.script.metadata.get("attempt") in self.stopped:
            raise Refused(STOPPED)
        self.active = run
        run.starting = asyncio.create_task(self._start(run, saved, with_optimizer))
        # Not stopped halfway: the Mac would go on loading the model, for nobody.
        await asyncio.shield(run.starting)

    async def _make_room(self, run: Run) -> None:
        """One run at a time. The last one may be over without having said so."""
        asked = time.monotonic()
        while (before := self.active) is not None:
            if before.ended is not None:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(ENDING_S):
                        await before.over.wait()
                        continue
                raise Refused(f"“{before.name}” is over, but its Mac isn't free yet.")
            if before.script.is_same_run(run.script):
                await self.finish(before, progress.Done(why=CARRIED_ON), goes_on=True)
            # A script that goes on from its own state, not another one that asks the same model.
            elif before.line == run.line and before.script.pid == run.script.pid:
                await self.finish(before, progress.Done(why=CARRIED_ON))
            elif (why := before.script.why_over()) or before.script.silent_for() > GONE_S:
                await self.finish(before, before.script.end(why or "The script went silent."))
            elif before.script is run.script or before.script.pid or before.script.seen > asked:
                raise Refused(f"One run at a time for now, and “{before.name}” is still going.")
            else:
                await asyncio.sleep(0.2)

    async def _start(self, run: Run, saved: Saved | None, with_optimizer: bool) -> None:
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
            from_state=saved.path if saved else None,
        )
        about = {k: whole(run.script.metadata.get(k)) for k in ("step", "steps", "examples")}
        run.numbers = Numbers(run.journal, about["step"] or 0)
        try:
            place = await self._place_for(run, saved, with_optimizer)
            info = await place.info()
        except (Refused, APIError) as e:
            if run.ended is not None:  # stopped meanwhile: ``finish`` is waiting for us
                raise
            code, message = (e.code, e.message) if isinstance(e, APIError) else ("no_mac", str(e))
            await self.finish(run, progress.Error(code=code, message=message))
            raise
        run.keep()
        if run.ended is not None:
            return
        host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
        started = progress.Started(
            job_id=run.journal.id, steps=about["steps"], examples=about["examples"], host=host
        )
        run.journal.add(started)
        run.journal.add(progress.Session(session_id=run.session_id))
        if run.journal.carried_on and (run.numbers.step or run.journal.steps):
            run.journal.add(progress.Resumed(from_step=run.numbers.step))
        run.numbers.clock.start(place.worked)

    async def _place_for(self, run: Run, saved: Saved | None, with_optimizer: bool) -> Place:
        """A Mac that has taken the run. Only one can carry on: the one with the saved state."""
        no = None
        while run.ended is None:
            place = await self.find_place(run, saved.run.mac if saved else None, no)
            if run.ended is not None:
                await place.close()
                break
            run.journal.about(host_name=place.name, host_id=place.id)
            try:
                if saved is None:
                    await run.create(place)
                else:
                    await run.carry_on(place, saved, with_optimizer)
                return place
            except APIError as e:
                await place.close()
                if saved is None and e.code in SAID_NO:
                    no = e.code
                elif saved is not None and e.code in ("checkpoint_not_found", "session_not_found"):
                    raise Refused(f"{place.name} no longer has {saved.path}. {KEPT}") from None
                else:
                    raise
        raise Refused(run.ended)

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
        for of, task in self._answers.values():
            if of is run or (isinstance(of, Sampler) and why != CARRIED_ON):
                task.cancel()
        cant_reach = isinstance(how, progress.Error) and how.code in CANT_REACH
        me = asyncio.current_task()
        if run.starting is not None and run.starting is not me:
            await asyncio.gather(run.starting, return_exceptions=True)
        try:
            if run.session_id and not cant_reach:
                with contextlib.suppress(APIError):  # it's gone already, or frees itself soon
                    await run.place.end(run.session_id)
        finally:
            self.active = None if self.active is run else self.active
            run.over.set()
        if run.session_id and not cant_reach and why != CARRIED_ON:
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
            run.journal.add(how)
        run.journal.close()
        if run.place is not None:
            await run.place.close()

    async def _bring(self, run: Run, how: Any) -> Any:
        """The newest named weights to sample from, onto this Mac."""
        newest = next((s for s in reversed(run.states) if s.kind == "sampler_weights"), None)
        if newest is None:
            return how
        try:
            event = await run.place.bring(newest.on_mac, run.journal.folder, run.journal.add)
        except (APIError, OSError, ValueError) as e:
            if not isinstance(how, progress.Done):
                return how
            why = f"The run is over, but its result couldn't be copied to this Mac: {in_short(e)}"
            return progress.Error(code="not_copied", message=why)
        run.journal.add(event)
        if isinstance(how, progress.Done):
            how.sampler_path = newest.on_mac
        return how

    def finish_soon(self, run: Run, how: Any) -> asyncio.Task:
        task = asyncio.create_task(self.finish(run, how))
        self._ends.add(task)
        task.add_done_callback(self._ends.discard)
        return task

    def lost(self, e: APIError) -> str:
        """The Mac says that the run can't go on. Returns what the script is told."""
        run, why = self.active, e.message
        if e.code == "session_not_found":
            why = NO_LONGER_THERE
        if run is None:
            return why
        if e.code != "stopped_by_host" and any(s.kind == "weights" for s in run.states):
            why += FROM_THE_LAST
        self.finish_soon(run, progress.Error(code=e.code, message=why))
        return why

    def stop(self, journal_id: str) -> None:
        run = self.active
        if run is not None and run.journal is not None and run.journal.id == journal_id:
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
        """Ends a run whose script is no longer there."""
        while True:
            await asyncio.sleep(1)
            run = self.active
            if run is not None and run.ended is None and (why := run.script.why_over()):
                self.finish_soon(run, run.script.end(why))
            for run_id, (_, pid) in list(self.coming.items()):
                if pid is not None and not alive(pid):
                    self.not_coming(run_id, progress.Error(code="cut_off", message=CUT_OFF))

    async def close(self) -> None:
        """PostLab is quitting."""
        for run_id in list(self.coming):
            self.not_coming(run_id, progress.Cancelled(step=0, why="PostLab was quit."))
        if (run := self.active) is not None and run.ended is None:
            self.finish_soon(run, progress.Cancelled(step=0, why="PostLab was quit."))
        await asyncio.gather(*self._ends, return_exceptions=True)

    async def sample(self, sampler: Sampler, *asked: Any) -> types.SampleResponse:
        run = self.active  # of the same line or not: the Mac has the file and the model
        if (
            run is None
            or run.base_model != sampler.base_model
            or (sampler.run is not None and sampler.run.mac != run.mac)
        ):
            raise Refused(
                f"{sampler.base_model} can only be asked while a run with it is going, for now."
            )
        return await run.sample(sampler, *asked)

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
                try:
                    return await work()
                except APIError as e:
                    if e.code in LOST and (isinstance(of, Sampler) or of.session_id):
                        raise Refused(self.lost(e)) from e
                    raise

            task = asyncio.create_task(in_turn())
            self._answers[request_id] = (of, task)
            run = of if isinstance(of, Run) else self.active
            if run is not None and run.numbers is not None:
                run.numbers.clock.asked()
                task.add_done_callback(run.numbers.clock.answered)
            if isinstance(of, Run):
                of.last = task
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

    def why_cancelled(self, request_id: str) -> str:
        of, _ = self._answers[request_id]
        return (of.ended if isinstance(of, Run) else None) or "The run it sampled from has ended."


def whole(number: str | None) -> int | None:
    return int(number) if number and number.isdecimal() else None


def in_short(e: Exception) -> str:
    return getattr(e, "message", None) or getattr(e, "strerror", None) or str(e)
