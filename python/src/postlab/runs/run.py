"""One run: its saved states, its numbers, and what its page shows (SPEC-gateway)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from postlab import _types as types
from postlab import progress
from postlab._client import APIError
from postlab.network import Computer, Need, is_team
from postlab.runs.journal import Journal, Numbers
from postlab.runs.saved import Sampler, Saved, now
from postlab.runs.script import Script
from postlab.runs.shelf import size_of
from postlab.runs.shown import Shown

RESTARTED = "PostLab was restarted, which ended this run."
KEPT_FOR_S = 24 * 3600  # saved states, by the engine
UNKNOWN_STEPS = 20  # that a script is taken to have left, if it doesn't say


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
        self.computer = Computer(self)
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
        self.newest: Sampler | None = None  # to sample from while the training goes on
        # Moving
        self.move: Callable[[Run, APIError | None], Awaitable[None]] | None = None
        # For its page
        self.loss = ""  # the one it learns with
        self.shown: Shown | None = None
        self._showing: asyncio.Task | None = None

    async def moves(self, e: APIError) -> None:
        await self.move(self, e)

    async def awake(self) -> None:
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
        run.line, run.computer.ended = d["line"], RESTARTED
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
        self.home, self.made_only_for_states, self.computer.ended = home, True, why
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.over.set()

    # What the script asks

    async def forward_backward(
        self, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        out = await self.computer.forward_backward(ask, forward_only)
        self.numbers.saw(ask.data, out.metrics, forward_only)
        if not forward_only:
            self._show(ask)
        return out

    def _show(self, ask: types.ForwardBackwardRequest) -> None:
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
        return await self.computer.optim_step(params)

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

    async def save(self, saved: Saved) -> None:
        await self.computer.save(saved)

    async def save_live(self, sampler: Sampler) -> None:
        """Weights without a name, to sample from."""
        await self.computer.save_live(sampler, Saved(self, "sampler_weights", "", None))
        if sampler.newest:
            self.newest = sampler

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        self.asking += 1
        try:
            return await self.computer.sample(sampler, ask)
        finally:
            self.asking -= 1
            self.is_quiet_now()

    def wrote(
        self,
        mac: str,
        used: list[types.SampledSequence],
        tokens: int,
        seconds: float,
        weights_s: float,
    ) -> None:
        one = self.numbers.wrote(mac, used, tokens, seconds)
        if weights_s:
            one.weights_s = round(weights_s, 1)
        self.numbers.show_written()

    def stepped(self, lr: float, worked: float | None, tokens: int) -> progress.Step:
        self.step_tokens = tokens
        return self.numbers.stepped(lr, worked)

    def saved(self, saved: Saved) -> None:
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

    def came(self, saved: Saved) -> None:
        saved.size = size_of(saved.here)
        self.keep()

    def computed_answers(self, seconds: float) -> None:
        self.numbers.clock.wrote(seconds)

    @property
    def ended(self) -> str | None:
        """Why."""
        return self.computer.ended

    @property
    def name(self) -> str:
        return self.script.name or self.id

    # What Network asks and says

    @property
    def step(self) -> int:
        return self.numbers.step

    def need(self) -> Need:
        rank = self.lora.get("rank", 32)
        return Need(self.base_model, run=self.journal.id, rank=rank, tokens=self.tokens_left)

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


def shape(run: Run) -> tuple[Any, ...]:
    """A Mac can write with an adapter only if the run's own on it is made the same way."""
    parts = (run.lora.get(f"train_{part}", True) for part in ("mlp", "attn", "unembed"))
    return run.lora.get("rank", 32), *parts


def whole(number: str | None) -> int | None:
    return int(number) if number and number.isdecimal() else None
