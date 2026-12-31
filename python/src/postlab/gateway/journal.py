"""A run's folder, the same as a job's: ``job.json``, ``progress.jsonl`` and later ``adapter/``
(SPEC-gateway: How it's built). No keys go in it, and no examples but the few answers that the run's
page shows (``shown.py``).

A recipe names its run (``training_run_id``). When it's carried on it's the same run, so it goes on
in the same folder.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from postlab import _types as types
from postlab import progress
from postlab.recipes.sl_basic import LogFile, full_disk_is_fine

Say = Callable[..., None]  # one event to the app
SAY_EVERY_S = 0.5  # how the writing goes


class Journal:
    def __init__(self, jobs: Path, say: Say, training_run_id: str | None = None, **about: Any):
        now = datetime.now().astimezone().replace(microsecond=0)
        before = _known(jobs, training_run_id) if training_run_id else None
        self.carried_on = before is not None
        if before is None:
            before = {
                "job_id": f"j_{now:%Y%m%d-%H%M%S}_{secrets.token_hex(2)}",
                "source": "code",
                "created_at": now.isoformat(),
            }
            if training_run_id:
                before["training_run_id"] = training_run_id
        self._about = before | about
        self.id: str = before["job_id"]
        self.folder = jobs / self.id
        self.folder.mkdir(parents=True, exist_ok=True)
        self._say = say
        self.steps = self._steps()
        self._log = LogFile(self.folder / "progress.jsonl")
        self._began = time.monotonic() - (self.steps[-1]["elapsed_s"] if self.steps else 0.0)
        self.about()

    def _steps(self) -> list[dict[str, Any]]:
        """What's in the log so far."""
        if not self.carried_on:
            return []
        found = []
        for line in (self.folder / "progress.jsonl").read_text().splitlines():
            with contextlib.suppress(ValueError):  # cut short: a full disk
                if (event := json.loads(line))["event"] == "step":
                    found.append(event)
        return found

    def about(self, **more: Any) -> None:
        """``job.json``: what the events don't say."""
        self._about |= more
        self.write("job.json", self._about)
        self._say(event="run", id=self.id)

    def add(self, event: progress.AnyEvent) -> None:
        line = event.to_line()
        self._log.add(line)
        self._say(event="progress", id=self.id, progress=json.loads(line))

    def show(self, event: progress.AnyEvent) -> None:
        """Only while the app is open: it isn't kept."""
        self._say(event="progress", id=self.id, progress=json.loads(event.to_line()))

    def write(self, name: str, content: Any) -> None:
        path = self.folder / name
        with full_disk_is_fine():
            path.with_suffix(".tmp").write_text(json.dumps(content, indent=2))
            os.replace(path.with_suffix(".tmp"), path)

    def elapsed(self) -> float:
        return round(time.monotonic() - self._began, 2)

    def close(self) -> None:
        self._log.file.close()


def _known(jobs: Path, training_run_id: str) -> dict[str, Any] | None:
    for file in jobs.glob("*/job.json"):
        with contextlib.suppress(ValueError, OSError):
            about = json.loads(file.read_text())
            if about.get("training_run_id") == training_run_id:
                # The app's notes on the Mac it had: that it's free, or that nothing is left there.
                return {k: v for k, v in about.items() if k not in ("freed_at", "finished_at")}
    return None


class Clock:
    """Where a step's time goes. A call is open from when the script asks until it's answered."""

    def __init__(self) -> None:
        self._calls = self._answers = 0  # open ones: of the run itself, and for answers
        self.start(None)

    def start(self, worked: float | None) -> None:
        """The Mac is ready. ``worked``: the seconds it computed until now."""
        self._since = time.monotonic()  # stands still while this Mac sleeps
        self._spent = {"busy": 0.0, "writing": 0.0, "script": 0.0}
        self._worked, self._wrote = worked or 0.0, 0.0

    def _until_now(self) -> None:
        now = time.monotonic()
        what = "busy" if self._calls else "writing" if self._answers else "script"
        self._spent[what] += now - self._since
        self._since = now

    def asked(self, for_answers: bool = False) -> None:
        self._until_now()
        self._calls += not for_answers
        self._answers += for_answers

    def answered(self, for_answers: bool = False) -> None:
        self._until_now()
        self._calls -= not for_answers
        self._answers -= for_answers

    def wrote(self, worked: float) -> None:
        """So long the run's own Mac computed for answers: that isn't training."""
        self._wrote += worked

    def step(self, worked: float | None) -> dict[str, float]:
        """The parts of the step that ends now. None if the Mac doesn't say how long it worked."""
        self._until_now()
        spent, trained = self._spent, (worked or 0.0) - self._worked - self._wrote
        self.start(worked)
        if worked is None:
            return {}
        mac = min(max(trained, 0.0), spent["busy"])
        parts = {"mac_s": mac, "sending_s": spent["busy"] - mac, "script_s": spent["script"]}
        if spent["writing"]:
            parts = {"writing_s": spent["writing"], **parts}
        return {name: round(seconds, 3) for name, seconds in parts.items()}


class Numbers:
    """What a run's calls mean: which ones were a step, and which ones only a check."""

    def __init__(self, journal: Journal, step: int = 0):
        self.journal = journal
        self.step = step
        self.clock = Clock()
        losses = [s.get("loss") for s in journal.steps if s["step"] <= step]
        self.first: float | None = losses[0] if losses else None
        self.last: float | None = losses[-1] if losses else None
        self._trained = _Sum()
        # Checks since the last training. One whose examples are then trained on with other weights
        # was the first half of a custom loss, not a check.
        self._checks: dict[int, _Sum] = {}
        self._told: float | None = None
        self._wrote: progress.Wrote | None = None
        self._said = 0.0

    def wrote(
        self, mac: str, used: list[types.SampledSequence], tokens: int, seconds: float
    ) -> progress.MacWrote:
        """A Mac wrote some answers, for the step that comes next."""
        if self._wrote is None:
            self._wrote = progress.Wrote(step=self.step + 1, answers=0, tokens=0, ended=0, macs=[])
        all_, one = self._wrote, next((m for m in self._wrote.macs if m.name == mac), None)
        if one is None:
            all_.macs.append(one := progress.MacWrote(name=mac))
        all_.answers += len(used)
        all_.tokens += sum(len(s.tokens) for s in used)
        all_.ended += sum(s.stop_reason == "stop" for s in used)
        one.answers += len(used)
        one.tokens += tokens
        one.seconds = round(one.seconds + seconds, 3)
        return one

    def show_written(self) -> None:
        """At once in the app. The file gets it with the step."""
        if (now := time.monotonic()) - self._said >= SAY_EVERY_S:
            self._said = now
            self.journal.show(self._wrote)

    def written(self) -> None:
        """All answers for this step are there."""
        wrote, self._wrote = self._wrote, None
        self._said = 0.0
        if wrote is not None:
            self.journal.add(wrote)

    def told(self, loss: float | None, held_out: float | None) -> None:
        """The script worked these out from the checks so far, so they mean nothing else."""
        checks, self._checks = self._checks, {}
        if loss is not None:
            self._told = loss
        if held_out is not None:
            tokens = sum(one.tokens for one in checks.values())
            self.journal.add(progress.HeldOut(step=self.step, loss=held_out, tokens=tokens))

    def saw(self, data: list[types.Datum], metrics: dict[str, float], forward_only: bool) -> None:
        one = _Sum()
        one.add(data, metrics)
        # Only compared, and only in memory: which examples these are, whatever their weights.
        which = hash(tuple(t for d in data for t in (-1, *d.loss_fn_inputs["target_tokens"].data)))
        if forward_only:
            self._checks[which] = one
            return
        if self._checks.pop(which, None) is not None:
            one.loss = None  # only the script knows it
        self.checked()
        self._trained += one

    def stepped(self, lr: float, worked: float | None = None) -> None:
        self.checked()
        self.written()
        self.step += 1
        t, self._trained = self._trained, _Sum()
        loss, self._told = t.mean() if self._told is None else self._told, None
        if loss is not None:
            self.first, self.last = self.first if self.first is not None else loss, loss
        self.journal.add(
            progress.Step(
                step=self.step,
                loss=loss,
                tokens=t.tokens,
                examples=t.examples,
                lr=lr,
                elapsed_s=self.journal.elapsed(),
                **self.clock.step(worked),
            )
        )

    def checked(self) -> None:
        """The checks so far were real ones: their loss is the held-out loss at this step."""
        checks, self._checks = self._checks, {}
        total = _Sum()
        for one in checks.values():
            total += one
        if (loss := total.mean()) is not None:
            self.journal.add(progress.HeldOut(step=self.step, loss=loss, tokens=total.tokens))


class _Sum:
    def __init__(self) -> None:
        self.loss: float | None = 0.0
        self.weight, self.tokens, self.examples = 0.0, 0, 0

    def add(self, data: list[types.Datum], metrics: dict[str, float]) -> None:
        self.loss = metrics["loss:sum"]
        for d in data:
            if (advantages := d.loss_fn_inputs.get("advantages")) is not None:
                self.weight += sum(a != 0 for a in advantages.data)
            elif (weights := d.loss_fn_inputs.get("weights")) is not None:
                self.weight += sum(weights.data)
            else:
                self.weight += d.model_input.length
            self.tokens += d.model_input.length
        self.examples += len(data)

    def __iadd__(self, other: _Sum) -> _Sum:
        known = self.loss is not None and other.loss is not None
        self.loss = self.loss + other.loss if known else None
        self.weight += other.weight
        self.tokens += other.tokens
        self.examples += other.examples
        return self

    def mean(self) -> float | None:
        """Per trained token, so a big batch doesn't look worse than a small one."""
        return None if self.loss is None or self.weight <= 0 else self.loss / self.weight
