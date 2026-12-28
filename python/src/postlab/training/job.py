"""A run's own process: ordinary training code, talking to PostLab on this Mac.

    python -m postlab.training.job <the run's folder>

``launch()`` starts it. It reads ``settings.json`` and the examples next to it, and writes
``run.json``; what it prints goes to ``run.log``.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import logging
import math
import os
import random
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import tinker

from postlab import _connect
from postlab._own_code import ServiceClient
from postlab.gateway.wire import KEPT, MAX_TOKENS_PER_EXAMPLE, STOPPED
from postlab.recipes.sl_basic import to_datum
from postlab.training import process
from postlab.training import run as run_module
from postlab.training.asking import in_words, ours, tokenizer_for
from postlab.training.run import ENDING_S, TrainingRun, TrainingRunStatus
from postlab.training.settings import Plan

STATE_EVERY_S = 10 * 60.0  # at most this much is done again after an interruption
KEPT_FOR_S = 24 * 3600.0  # a state, by the Mac that has it
NO_FURTHER = 3  # carried on this often without one more step: it's not the connection
WAITS_S = (2, 5, 15, 30, 60, 120, 300)  # between tries to get the Mac back
LOOK_AT_ONCE = 64


class Stopped(BaseException):
    """``TrainingRun.close()``. BaseException, so that nothing on the way up swallows it."""


class CannotGoOn(Exception):
    pass


def rate(plan: Plan, done: int, steps: int) -> float:
    """The learning rate of the next step, as Dojo's engine works it out."""
    if plan.lr_warmup and done <= plan.lr_warmup:
        return plan.lr * done / plan.lr_warmup
    if plan.lr_decay == "constant":
        return plan.lr
    if done > steps:
        return plan.lr_min
    if plan.lr_decay == "inverse-square-root":
        slower = math.sqrt(max(plan.lr_warmup, 1)) / math.sqrt(max(done, 1))
        return max(plan.lr_min, plan.lr * slower)
    part = (done - plan.lr_warmup) / max(steps - plan.lr_warmup, 1)
    left = 1 - part if plan.lr_decay == "linear" else (math.cos(math.pi * part) + 1) / 2
    return plan.lr_min + left * (plan.lr - plan.lr_min)


def shuffled(count: int, plan: Plan, number: int) -> tuple[int, ...]:
    """Pass ``number`` over the examples. Each has its own order."""
    return _shuffled(count, plan.seed + number if plan.shuffle else None)


@lru_cache(maxsize=2)  # a batch takes from two passes at most, or it's a tiny set
def _shuffled(count: int, seed: int | None) -> tuple[int, ...]:
    order = list(range(count))
    if seed is not None:
        random.Random(seed).shuffle(order)
    return tuple(order)


def due(done: int, every: int | None, steps: int, in_a_pass: int | None) -> bool:
    """After this step? Always after the last one and at the end of a pass, as in Dojo."""
    if every is None:
        return False
    return done == steps or done % every == 0 or (in_a_pass is not None and done % in_a_pass == 0)


@dataclass(frozen=True)
class Example:
    tokens: list[int]
    targets: list[int]  # the token after each one
    counts: list[float]  # 1 where the target is something to learn, 0 where it isn't


def one_chat(job: Job, chat: list[dict[str, Any]]) -> Example | None:
    """A conversation in the model's own chat format. The assistant's words count."""
    made, _ = to_datum(job.tokenizer, chat, sys.maxsize, job.plan.template)
    targets, counts = (made.loss_fn_inputs[k].data for k in ("target_tokens", "weights"))
    return Example(made.model_input.to_ints(), targets, counts) if any(counts) else None


def datum(example: Example, weights: list[float]) -> tinker.Datum:
    """What's sent: the loss is each target's, times its weight, all added up."""
    count = [len(example.targets)]
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(example.tokens),
        loss_fn_inputs={
            "target_tokens": tinker.TensorData(data=example.targets, dtype="int64", shape=count),
            "weights": tinker.TensorData(data=weights, dtype="float32", shape=count),
        },
    )


def recipe_of(folder: Path, about: dict[str, Any]) -> Any:
    """The recipe the run was started with, with its settings."""
    name = about["module"]
    if "beside" not in about:
        module = importlib.import_module(name)
    else:
        name = "recipe" if name == "__main__" else name
        sys.path.insert(0, about["beside"])
        spec = importlib.util.spec_from_file_location(name, folder / "recipe.py")
        module = sys.modules[name] = importlib.util.module_from_spec(spec)
        run_module.only_reading = True
        # A script without ``if __name__ == "__main__"`` starts its run here again. It has the
        # recipe by then.
        with contextlib.suppress(run_module.OnlyReading):
            spec.loader.exec_module(module)
        run_module.only_reading = False
    return getattr(module, about["name"])(**about["own"])


class Job:
    """What a recipe's loop has: the examples, the model on its Mac, and how far it is.

    ``client`` trains (``forward_backward``, ``optim_step``, ``forward``). If its Mac goes, the
    loop is called again with another, from the last state.
    """

    client: tinker.TrainingClient
    examples: list[Any]
    held_back: list[Any]
    steps: int

    def __init__(self, run: TrainingRun, tokenizer: Any = None):
        self.run = run
        settings = json.loads((run.folder / "settings.json").read_text())
        self.settings, self.plan = settings, Plan(**settings["plan"])
        self.model = settings["model"]
        self.service: tinker.ServiceClient | None = None
        self.wandb: Any = None
        self.tokenizer = tokenizer
        self.states = 0

    # For the loop

    @property
    def step(self) -> int:
        """How many are done."""
        return self.run.step

    @property
    def at_start(self) -> bool:
        return self.step == (self.plan.start or 0)

    @property
    def time_to_check(self) -> bool:
        every, last = self.plan.eval_interval, self.step == self.steps
        return last or due(self.step, every, self.steps, self.in_a_pass)

    def lr(self) -> float:
        """The next step's learning rate."""
        return rate(self.plan, self.step, self.steps)

    def adam(self, lr: float) -> tinker.AdamParams:
        plan = self.plan
        return tinker.AdamParams(
            learning_rate=lr,
            beta1=plan.betas[0],
            beta2=plan.betas[1],
            eps=plan.eps,
            weight_decay=plan.weight_decay,
            grad_clip_norm=plan.clip,
        )

    def look(self, data: list[tinker.Datum]) -> tuple[float, list[list[float]]]:
        """The loss, and how likely each target is (its logarithm). Nothing is learned."""
        parts = [
            self.client.forward(data[i : i + LOOK_AT_ONCE], "cross_entropy")
            for i in range(0, len(data), LOOK_AT_ONCE)
        ]
        found = [p.result() for p in parts]
        likely = [out["logprobs"].data for f in found for out in f.loss_fn_outputs]
        return sum(f.metrics["loss:sum"] for f in found), likely

    def once(self, name: str, make: Callable[[], Any]) -> Any:
        """Made once, and kept with the run until it's complete: after a break it's there."""
        path = self.run.folder / f"once-{name}.json"
        if not path.exists():
            process.write_json(path, make())
        return json.loads(path.read_text())

    def report(self, **numbers: float) -> None:
        """``loss`` or ``held_out`` for the app's charts. Only for a loss that's worked out here:
        otherwise PostLab sees it by itself."""
        url, key = _connect.find()
        # A Mac that's gone is noticed by the next call, which says why.
        with contextlib.suppress(httpx.HTTPError):
            httpx.post(
                f"{url.rstrip('/')}/api/v1/postlab/report",
                json={"model_id": self.client.model_id, **numbers},
                headers={"X-API-Key": key},
            )

    def count(self, **numbers: float) -> None:
        """One more step is done, and this is how it went."""
        self.run.step += 1
        self.tell(numbers)

    def tell(self, numbers: dict[str, float]) -> None:
        """Shows numbers of any name, in the log and the run's metrics."""
        self.run.metrics |= numbers
        print(
            f"step {self.step}/{self.steps} "
            + " ".join(f"{name}={value:.4g}" for name, value in numbers.items())
        )
        if self.wandb is not None:
            self.wandb.log(numbers, step=self.step)

    def save_if_due(self) -> None:
        """A checkpoint, or else what the run would carry on from."""
        if due(self.step, self.save_every, self.steps, self.in_a_pass):
            self.checkpoint()
        elif time.monotonic() - self.state_at >= STATE_EVERY_S:
            self.states += 1  # two names in turn, so the last one is whole until this one is
            name = f"carry-on-{self.states % 2}"
            self.keep(ours(self.client.save_state(name, overwrite=True).result().path))
        self.run.write()

    # The examples

    def prepare(self) -> None:
        self.say("preparing the data")
        if self.tokenizer is None:
            self.tokenizer = tokenizer_for(self.model, self.settings["revision"])
        self.recipe = recipe_of(self.run.folder, self.settings["recipe"])
        self.examples = self.read("train.jsonl")
        self.held_back = self.read("eval.jsonl")
        if len(self.examples) < self.plan.batch:
            raise CannotGoOn(
                f"There are {len(self.examples)} examples, and each step takes {self.plan.batch}."
            )
        self.in_a_pass = len(self.examples) // self.plan.batch if self.plan.epochs else None
        self.steps = self.in_a_pass * self.plan.epochs if self.in_a_pass else self.plan.steps
        every = self.plan.save_interval
        if every is None:  # as in Dojo: at the end of each pass, or of the run
            every = sys.maxsize if self.plan.epochs else self.steps
        self.save_every = every if self.plan.save else None
        self.run.steps = self.steps

    def read(self, name: str) -> list[Any]:
        path = self.run.folder / name
        if not path.exists():
            return []
        found, left_out = [], 0
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            try:
                example = self.recipe.prepare(self, json.loads(line))
            except Exception as e:  # the chat format's own code says what it can't take
                raise CannotGoOn(f"example {number}: {e}") from None
            if example is None:
                continue
            parts = [example] if isinstance(example, Example) else example
            if any(len(part.tokens) > MAX_TOKENS_PER_EXAMPLE for part in parts):
                left_out += 1
            else:
                found.append(example)
        if left_out:
            print(
                f"{left_out:,} of {left_out + len(found):,} examples in {name} are longer than "
                f"{MAX_TOKENS_PER_EXAMPLE:,} tokens. They were left out."
            )
        return found

    # The Mac

    def open(self) -> tinker.TrainingClient:
        state = self.run.state
        step = state["step"] if state else self.plan.start or 0
        about = {
            "training_run_id": self.run.training_run_id,
            "steps": self.steps,
            "examples": len(self.examples),
            "step": step,
        }
        self.leave("interrupted")
        self.service = ServiceClient(
            user_metadata={k: str(v) for k, v in about.items()},
            display_name=self.settings["name"] or self.run.training_run_id,
        )
        path, with_optimizer = (state["path"], True) if state else self.beginning()
        if path is None:
            client = self.service.create_lora_training_client(
                self.model, rank=self.plan.lora_rank, seed=self.plan.init_seed
            )
        elif with_optimizer:
            client = self.service.create_training_client_from_state_with_optimizer(path, self.model)
        else:
            client = self.service.create_training_client_from_state(path, self.model)
        client = client.result()
        self.run.step = step
        self.state_at = time.monotonic()
        return client

    def beginning(self) -> tuple[str | None, bool]:
        """What the run starts from."""
        if self.settings["from_checkpoint"]:
            return self.settings["from_checkpoint"], False
        return self.plan.load or None, self.plan.load_optimizer

    def leave(self, how: str) -> None:
        service, self.service = self.service, None
        if service is not None:
            with contextlib.suppress(tinker.TinkerError, TimeoutError):
                service.close(how).result(timeout=ENDING_S)

    # Training

    def train(self) -> None:
        """Until the last step, whatever comes between."""
        tries, fails, best, since = 0, 0, -1, time.time()
        trained = self.run.state is not None  # before that, a reason not to start is the answer
        while True:
            opened = False
            try:
                self.client = self.open()
                opened = trained = True
                if best >= 0:
                    print(f"carrying on after step {self.run.step}")
                self.go()
                return
            except tinker.TinkerError as e:
                why = in_words(e)
            if STOPPED in why:
                raise Stopped(why)
            if self.run.step > best:
                tries, fails, best, since = 0, 0, self.run.step, time.time()
            tries += opened
            if not trained or KEPT in why or tries >= NO_FURTHER:
                raise CannotGoOn(why)
            if time.time() - since > KEPT_FOR_S:
                raise CannotGoOn(f"{why} {KEPT}")
            self.say(f"waiting to carry on after step {self.run.step}", why)
            time.sleep(WAITS_S[min(fails, len(WAITS_S) - 1)])
            fails += 1

    def go(self) -> None:
        self.say("training")
        self.recipe.train(self)
        if self.step < self.steps and self.save_every:  # its loop ended early
            self.checkpoint()
        # What **Try it** in the app and ``Endpoint`` ask.
        self.client.save_weights_for_sampler("final").result()

    def checkpoint(self) -> None:
        name = f"iter_{self.step:07d}"
        path = ours(self.client.save_state(name).result().path)
        self.client.save_weights_for_sampler(name).result()
        self.run.saved = [s for s in self.run.saved if s["name"] != name]
        self.run.saved.append({"name": name, "path": path, "time": time.time()})
        self.keep(path)
        print(f"saved {name}")

    def keep(self, path: str) -> None:
        self.run.state = {"path": path, "step": self.run.step, "time": time.time()}
        self.state_at = time.monotonic()
        self.run.write()

    # Telling

    def say(self, what: str, why: str = "") -> None:
        self.run.framework_status = what
        self.run.write()
        print(f"{what}: {why}" if why else what)

    def start_wandb(self) -> None:
        about = self.settings["wandb"]
        if about is None:
            return
        import wandb

        self.wandb = wandb.init(
            project=about["project"] or None,
            entity=about["entity"] or None,
            group=about["group"] or None,
            name=about["exp_name"] or self.run.training_run_id,
            id=self.run.training_run_id,
            resume="allow",
            dir=self.run.folder,
            config=self.run.config,
        )


def main(folder: Path, tokenizer: Any = None) -> int:
    run = TrainingRun.from_id(folder.name)
    run.status, run.error_message = TrainingRunStatus.RUNNING, None
    training = Job(run, tokenizer)
    if threading.current_thread() is threading.main_thread():

        def stop(*_: Any) -> None:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise Stopped

        signal.signal(signal.SIGTERM, stop)
    how = "errored"
    try:
        training.prepare()
        training.start_wandb()
        training.train()
        run.status, how = TrainingRunStatus.COMPLETED, "success"
        run.completed_at = int(time.time())
    except Stopped as e:  # with words: in the app
        run.status = TrainingRunStatus.CANCELLED if e.args else TrainingRunStatus.STOPPED
        run.error_message, how = str(e) or None, "interrupted"
    except CannotGoOn as e:
        run.status, run.error_message = TrainingRunStatus.FAILED, str(e)
    except Exception as e:
        run.status = TrainingRunStatus.FAILED
        run.error_message = f"{type(e).__name__}: {e}"
        raise
    finally:
        training.leave(how)
        run.framework_status = None
        run.ended_at = int(time.time())
        run.duration_seconds = run.ended_at - run.started_at
        if run.status is TrainingRunStatus.COMPLETED:  # nothing needs them any more
            for file in [folder / "train.jsonl", folder / "eval.jsonl", *folder.glob("once-*")]:
                file.unlink(missing_ok=True)
        run.write()
        if training.wandb is not None:
            training.wandb.finish(exit_code=int(run.status is not TrainingRunStatus.COMPLETED))
        print(run.error_message or run.status.value, flush=True)
    return int(run.status is not TrainingRunStatus.COMPLETED)


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    # The log is for people: not each time the SDK asks again, or that there's no PyTorch here.
    logging.getLogger("tinker").setLevel(logging.ERROR)
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    # Recipes import this module by its name, and it must be the same one.
    sys.exit(importlib.import_module("postlab.training.job").main(Path(sys.argv[1])))
