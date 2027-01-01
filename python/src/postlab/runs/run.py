"""One run: the order of its calls, its saved states, and its Macs (SPEC-gateway). When its Mac is
gone, it goes on at another with the same numbers (SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import sys
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from postlab import _types as types
from postlab import models, progress
from postlab._client import APIError
from postlab._refused import Refused, in_short
from postlab.network import Computer, Need
from postlab.network import place as places
from postlab.network.answers import Answers, NotNow, Writer
from postlab.network.keep import Keep
from postlab.network.place import LORA_ALPHA, LOST, Place
from postlab.network.sharing import Sharing
from postlab.network.team import CANT_WRITE, Hand, Team
from postlab.runs.journal import Journal, Numbers
from postlab.runs.saved import Sampler, Saved, is_team, now
from postlab.runs.script import Script
from postlab.runs.shelf import size_of
from postlab.runs.shown import Shown

RESTARTED = "PostLab was restarted, which ended this run."
LIVE_SAMPLERS = 8  # sampling clients made without a name: each is a file on the Mac
KEPT_FOR_S = 24 * 3600  # saved states, by the engine
COPY_EVERY_S = 10 * 60.0
UNKNOWN_STEPS = 20  # that a script is taken to have left, if it doesn't say
SLOW_FOR_S = 30 * 60.0  # then a copy is tried again
KEEP_FREE = 5 * 2**30  # with less on this Mac's disk, no more copies
TOO_OLD = (
    f"This sampling client is too old. Of those made without a name, the newest {LIVE_SAMPLERS} "
    "work. Use save_weights_for_sampler(name) to keep one."
)
GONE_WITH_ITS_MAC = (
    "These weights were only on a Mac that left. Make a new sampling client from the training one."
)
KEPT = "Saved states are kept for 24 hours."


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
        self.saw: Callable[..., None] = lambda *_: None  # how fast its Macs were
        self.asked = now()
        self.computer = Computer(self)
        self.lost: Callable[[Hand], None] | None = None  # one of its Macs
        self.gives_up: Callable[[float], Awaitable[bool]] | None = None
        self.step_tokens = 0  # in the last one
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
        self.live: deque[Sampler] = deque()
        self.newest: Sampler | None = None  # to sample from while the training goes on
        # Moving
        self.move: Callable[[Run, APIError | None], Awaitable[None]] | None = None
        self.unstepped = False  # gradients that no step has used yet
        self.calls: Keep | None = None
        self.copied_at = time.monotonic()
        self.copy: tuple[int, dict[str, str], Team] | None = None  # made there, and not here yet
        self.slow_until = 0.0
        self.bringing: asyncio.Task | None = None
        # Writing
        self.answers: Answers | None = None  # once some are asked for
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
        self.computer.team, self.computer.session_id = team, team.hands[0].session_id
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
        steps, team = 0, self.computer.team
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
        if self.computer.lent and not self.ended:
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
    def kept(cls, id: str, d: dict[str, Any]) -> Run:
        script_id, _, number = id.rsplit(":", 2)
        script = Script(script_id, None, {})
        run = cls(script, int(number), d["base_model"], d["lora"], d["metadata"])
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
        async with self.computer.order:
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
        async with self.computer.order:
            out = await self._there(lambda team: team.optim_step(params))
            self.calls.add("step", params.model_dump_json().encode())
            self.unstepped = False
            step = self.numbers.stepped(params.learning_rate, self.computer.team.worked)
            self.step_tokens = self.computer.team.last.tokens
            trained = self.sharing.of_step(self.computer.team, self.numbers.step, self.base_model)
            if trained is not None:
                self.journal.add(trained)
            self.saw(self.base_model, self.computer.team.last.macs[0].hand.id, step, trained)
            await self._share()
            if time.monotonic() - self.copied_at >= COPY_EVERY_S:
                await self.copy_now()
            return out

    async def _share(self) -> None:
        """Between two steps, the Macs that take part may change."""
        team = self.computer.team
        there = [h for h in self.computer.helpers.values() if h.hand is not None and not h.why_gone]
        new = [h for h in there if h.hand not in team.hands and h.may_train]
        try:
            ready = [h.hand for h in new if h.meets(team)]
            self.sharing.writes = self.answers is not None
            await self.sharing.between_steps(team, ready, self.steps_left)
        except APIError as e:
            if e.code not in LOST:
                raise
            await self.move(self, e)

    def says(self, what: str) -> int | None:
        """``step`` (done before), ``steps`` or ``examples``, if the script gave them along
        (``user_metadata``), with the run or with its client."""
        return whole(({**self.script.metadata, **(self.metadata or {})}).get(what))

    @property
    def steps_left(self) -> int:
        """A script that doesn't say how many: as many again as it did already."""
        done, steps = self.numbers.step, self.says("steps")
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
        async with self.computer.order:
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

        async with self.computer.order:
            try:
                await self._there(work)
            except places.TooSlow:
                raise Refused("That Mac is too slow to bring the weights here.") from None
        return folder

    async def save_live(self, sampler: Sampler) -> None:
        """Unnamed weights to sample from. Only the newest few stay on the Mac."""
        async with self.computer.order:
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
        for helper in self.computer.helpers.values() if self.answers is not None else ():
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
            for helper in self.computer.helpers.values():  # they train already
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
        helper = next((h for h in self.computer.helpers.values() if h.writer is writer), None)
        mac = helper.place.name if helper else self.computer.team.name if self.computer.team else ""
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
            if self.computer.team is None and not self.ended:
                async with self.computer.order:  # it's moving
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
                if self.computer.team is not team:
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
                async with self.computer.order:  # the run's own calls notice by themselves
                    if self.computer.team is team and not self.ended:
                        await self.move(self, e)

    # Copies, while the training goes on

    async def copy_now(self) -> None:
        """Only right after a step: a state leaves out gradients that no step has used."""
        now = time.monotonic()
        if self.unstepped or self.copy is not None or now < self.slow_until:
            return
        if shutil.disk_usage(self.journal.folder).free < KEEP_FREE:
            return
        self.copied_at, team = now, self.computer.team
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
        while (team := self.computer.team) is not None:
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
            if team is self.computer.team and not self.ended:  # else it's of no use any more
                self.calls.copied(mark, folder)
        finally:
            self.copy = None

    @property
    def name(self) -> str:
        return self.script.name or self.id

    # What Network asks

    def need(self) -> Need:
        rank = self.lora.get("rank", 32)
        return Need(self.base_model, run=self.journal.id, rank=rank, tokens=self.tokens_left)

    def only_on(self) -> str | None:
        if self.origin is None or self.calls.copy is not None or self.origin[0].here is not None:
            return None
        return next((mac for mac in reversed(self.origin[0].on) if not is_team(mac)), None)

    async def keep_all(self) -> None:
        if any(self.calls.since()):
            await self.copy_now()
            if self.bringing is not None:
                await asyncio.wait([self.bringing])

    @property
    def quiet_s(self) -> float | None:
        return time.monotonic() - self.quiet_since if self.is_quiet else None

    def belongs_with(self, other: Run) -> bool:
        pids = {other.script.pid, self.script.pid}
        return (
            self.script.only_asks
            or other.script is self.script
            or len(pids) == 1
            or None in pids  # it may be the same script, which would wait forever
        )

    def goes_on_from(self, other: Run) -> bool:
        return self.origin is not None and self.origin[0].run is other

    def tell(self, event: Any) -> None:
        self.journal.add(event)

    def is_at(self, mac: str, mac_id: str) -> None:
        self.journal.about(host_name=mac, host_id=mac_id)

    @property
    def is_quiet(self) -> bool:
        return not self.asking and (self.last is None or self.last.done())

    def is_quiet_now(self, _: Any = None) -> None:
        self.quiet_since = time.monotonic()

    def _team(self) -> Team:
        if self.ended:
            raise Refused(self.ended)
        if self.computer.team is None:
            raise Refused("This run never started. See the error of the call that made it.")
        return self.computer.team


def shape(run: Run) -> tuple[Any, ...]:
    """A Mac can write with an adapter only if the run's own on it is made the same way."""
    parts = (run.lora.get(f"train_{part}", True) for part in ("mlp", "attn", "unembed"))
    return run.lora.get("rank", 32), *parts


def whole(number: str | None) -> int | None:
    return int(number) if number and number.isdecimal() else None
