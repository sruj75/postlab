"""A run's own process: ordinary training code, talking to PostLab on this Mac.

    python -m postlab.training.job <the run's folder>

``launch()`` starts it. It reads ``settings.json`` and the chats next to it, and writes
``run.json``; what it prints goes to ``run.log``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import random
import signal
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import tinker

from postlab._own_code import ServiceClient
from postlab.gateway.wire import KEPT, MAX_TOKENS_PER_EXAMPLE, STOPPED
from postlab.recipes.sl_basic import to_datum
from postlab.training.asking import in_words, ours, tokenizer_for
from postlab.training.run import ENDING_S, TrainingRun, TrainingRunStatus
from postlab.training.settings import Plan

STATE_EVERY_S = 10 * 60.0  # at most this much is done again after an interruption
KEPT_FOR_S = 24 * 3600.0  # a state, by the Mac that has it
NO_FURTHER = 3  # carried on this often without one more step: it's not the connection
WAITS_S = (2, 5, 15, 30, 60, 120, 300)  # between tries to get the Mac back
HELD_OUT_AT_ONCE = 64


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


class Order:
    """Which examples each step takes. Shuffled anew for each pass, as in Dojo; what a pass has
    left over begins the next batch."""

    def __init__(self, plan: Plan, count: int):
        self.plan, self.count = plan, count
        self._pass = lru_cache(maxsize=2)(self._shuffled)

    def _shuffled(self, number: int) -> list[int]:
        order = list(range(self.count))
        if self.plan.shuffle:
            random.Random(self.plan.seed + number).shuffle(order)
        return order

    def batch(self, done: int) -> list[int]:
        first = done * self.plan.batch
        places = (divmod(i, self.count) for i in range(first, first + self.plan.batch))
        return [self._pass(number)[at] for number, at in places]


def due(done: int, every: int | None, steps: int, in_a_pass: int | None) -> bool:
    """After this step? Always after the last one and at the end of a pass, as in Dojo."""
    if every is None:
        return False
    return done == steps or done % every == 0 or (in_a_pass is not None and done % in_a_pass == 0)


Example = tuple[list[int], list[int], list[float]]  # tokens, the next ones, which count


def read_chats(path: Path, tokenizer: Any, template: dict[str, Any]) -> tuple[list[Example], int]:
    """And how many were too long."""
    found, left_out = [], 0
    with path.open() as f:
        for number, line in enumerate(f, start=1):
            try:
                datum, _ = to_datum(tokenizer, json.loads(line), sys.maxsize, template)
            except Exception as e:  # the chat format's own code says what it can't take
                raise CannotGoOn(f"example {number}: {e}") from None
            targets, weights = (datum.loss_fn_inputs[k].data for k in ("target_tokens", "weights"))
            if len(targets) > MAX_TOKENS_PER_EXAMPLE:
                left_out += 1
            elif any(weights):
                found.append((datum.model_input.to_ints(), targets, weights))
    return found, left_out


def as_batch(examples: list[Example]) -> list[tinker.Datum]:
    """The loss is the mean over all tokens that count, as in Dojo. Tinker adds it up."""
    total = sum(sum(weights) for _, _, weights in examples)
    return [
        tinker.Datum(
            model_input=tinker.ModelInput.from_ints(tokens),
            loss_fn_inputs={
                "target_tokens": tinker.TensorData(
                    data=targets, dtype="int64", shape=[len(targets)]
                ),
                "weights": tinker.TensorData(
                    data=[w / total for w in weights], dtype="float32", shape=[len(weights)]
                ),
            },
        )
        for tokens, targets, weights in examples
    ]


class Training:
    def __init__(self, run: TrainingRun, tokenizer: Any = None):
        self.run = run
        settings = json.loads((run.folder / "settings.json").read_text())
        self.settings, self.plan = settings, Plan(**settings["plan"])
        self.model = settings["model"]
        self.service: tinker.ServiceClient | None = None
        self.wandb: Any = None
        self.tokenizer = tokenizer
        self.states = 0

    # The examples

    def prepare(self) -> None:
        self.say("preparing the data")
        if self.tokenizer is None:
            self.tokenizer = tokenizer_for(self.model, self.settings["revision"])
        self.data = self.read("train.jsonl")
        self.held_out = self.read("eval.jsonl")
        if len(self.data) < self.plan.batch:
            raise CannotGoOn(
                f"There are {len(self.data)} examples, and each step takes {self.plan.batch}."
            )
        self.order = Order(self.plan, len(self.data))
        self.in_a_pass = len(self.data) // self.plan.batch if self.plan.epochs else None
        self.steps = self.in_a_pass * self.plan.epochs if self.in_a_pass else self.plan.steps
        every = self.plan.save_interval
        if every is None:  # as in Dojo: at the end of each pass, or of the run
            every = sys.maxsize if self.plan.epochs else self.steps
        self.save_every = every if self.plan.save else None
        self.run.steps = self.steps

    def read(self, name: str) -> list[Example]:
        path = self.run.folder / name
        if not path.exists():
            return []
        found, left_out = read_chats(path, self.tokenizer, self.plan.template)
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
            "examples": len(self.data),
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
                client = self.open()
                opened = trained = True
                if best >= 0:
                    print(f"carrying on after step {self.run.step}")
                self.go(client)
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

    def go(self, client: tinker.TrainingClient) -> None:
        plan, run = self.plan, self.run
        self.say("training")
        if self.held_out and run.step == (plan.start or 0):
            self.check(client)
        while run.step < self.steps:
            lr = rate(plan, run.step, self.steps)
            batch = as_batch([self.data[i] for i in self.order.batch(run.step)])
            counted = client.forward_backward(batch, "cross_entropy")
            stepped = client.optim_step(
                tinker.AdamParams(
                    learning_rate=lr,
                    beta1=plan.betas[0],
                    beta2=plan.betas[1],
                    eps=plan.eps,
                    weight_decay=plan.weight_decay,
                    grad_clip_norm=plan.clip,
                )
            )
            loss = counted.result().metrics["loss:sum"]
            stepped.result()
            run.step += 1
            self.tell({"loss": loss, "lr": lr})
            if self.held_out and (
                run.step == self.steps
                or due(run.step, plan.eval_interval, self.steps, self.in_a_pass)
            ):
                self.check(client)
            if due(run.step, self.save_every, self.steps, self.in_a_pass):
                self.checkpoint(client)
            elif time.monotonic() - self.state_at >= STATE_EVERY_S:
                self.states += 1  # two names in turn, so the last one is whole until this one is
                name = f"carry-on-{self.states % 2}"
                self.keep(ours(client.save_state(name, overwrite=True).result().path))
            run.write()
        # What **Try it** in the app and ``Endpoint`` ask.
        client.save_weights_for_sampler("final").result()

    def check(self, client: tinker.TrainingClient) -> None:
        """The loss on examples that are never trained on."""
        batch = as_batch(self.held_out)
        parts = [
            client.forward(batch[i : i + HELD_OUT_AT_ONCE], "cross_entropy")
            for i in range(0, len(batch), HELD_OUT_AT_ONCE)
        ]
        self.tell({"eval/loss": sum(p.result().metrics["loss:sum"] for p in parts)})

    def checkpoint(self, client: tinker.TrainingClient) -> None:
        name = f"iter_{self.run.step:07d}"
        path = ours(client.save_state(name).result().path)
        client.save_weights_for_sampler(name).result()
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

    def tell(self, numbers: dict[str, float]) -> None:
        self.run.metrics |= numbers
        print(
            f"step {self.run.step}/{self.steps} "
            + " ".join(f"{name}={value:.4g}" for name, value in numbers.items())
        )
        if self.wandb is not None:
            self.wandb.log(numbers, step=self.run.step)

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
    training = Training(run, tokenizer)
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
            for name in ("train.jsonl", "eval.jsonl"):
                (folder / name).unlink(missing_ok=True)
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
    sys.exit(main(Path(sys.argv[1])))
