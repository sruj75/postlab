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
import secrets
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

from postlab import _connect, models
from postlab._own_code import RestClient, ServiceClient
from postlab.gateway.wire import AGAIN, KEPT, STOPPED
from postlab.recipes.sl_basic import _render, to_datum
from postlab.training import process
from postlab.training import run as run_module
from postlab.training.answers import Question, Scorer, Scoring, ScoringFailed, Try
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
    if "beside" not in about:
        module = importlib.import_module(about["module"])
    else:
        module = _read(folder / "recipe.py", about)
    functions = {
        name: getattr(_read(folder / f"{name}.py", one), one["name"])
        for name, one in about.get("functions", {}).items()
    }
    return getattr(module, about["name"])(**about["own"], **functions)


def _read(file: Path, about: dict[str, str]) -> Any:
    """Your file as it was when the run was started."""
    name = "recipe" if about["module"] == "__main__" else about["module"]
    sys.path.insert(0, about["beside"])
    spec = importlib.util.spec_from_file_location(name, file)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    run_module.only_reading = True
    # A script without ``if __name__ == "__main__"`` starts its run here again. It has the recipe
    # by then.
    with contextlib.suppress(run_module.OnlyReading):
        spec.loader.exec_module(module)
    run_module.only_reading = False
    return module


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
        self.scorer: Scorer | None = None
        self.has_mac = False
        self.states = 0
        self.attempt = secrets.token_hex(8)  # tells the gateway it's still this process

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

    @property
    def name(self) -> str:
        return run_module.title(self.settings, self.run.training_run_id)

    def ask(
        self,
        model: str,
        chats: list[list[dict[str, str]]],
        *,
        name: str,
        temperature: float,
        max_tokens: int,
        template: dict[str, Any] | None = None,
    ) -> list[str | None]:
        """An untrained model's answer to each chat, or None if it was cut off. They're kept with
        the run under ``name``, so each is asked once. Only before training: a run has one Mac."""
        file = self.run.folder / f"answers-{name}.jsonl"

        def there() -> list[str | None]:
            return [json.loads(x) for x in file.read_text().splitlines()] if file.exists() else []

        def work() -> None:
            self.leave("interrupted", AGAIN)
            service = self.service = ServiceClient(
                user_metadata={
                    "training_run_id": f"{self.run.training_run_id}:answers",
                    "attempt": self.attempt,
                },
                display_name=f"{self.name}: the answers",
            )
            # A Mac is only had by training, for now. This never takes a step.
            service.create_lora_training_client(model, rank=1).result()
            sampler = service.create_sampling_client(base_model=model)
            self.has_mac = True
            params = tinker.SamplingParams(max_tokens=max_tokens, temperature=temperature)
            with file.open("a") as f:
                for number in range(len(there()), len(chats)):
                    self.say(f"asking {model}: {number + 1:,} of {len(chats):,}", quiet=number % 20)
                    prompt = tinker.ModelInput.from_ints(
                        _render(tokenizer, chats[number], True, template)
                    )
                    (out,) = sampler.sample(prompt, 1, params).result().sequences
                    whole = str(out.stop_reason) != "length"
                    text = tokenizer.decode(out.tokens, skip_special_tokens=True).strip()
                    f.write(json.dumps(text if whole else None) + "\n")
                    f.flush()

        if file.exists() and not (text := file.read_text()).endswith("\n"):
            file.write_text(text[: text.rfind("\n") + 1])  # cut off while it was written
        if len(there()) < len(chats):
            same = model == self.model
            tokenizer = self.tokenizer if same else tokenizer_for(model, None)
            self.through(work, lambda: len(there()), "answer")
            self.leave("success")
        found = there()
        if cut := found.count(None):
            print(
                f"{cut:,} of {len(found):,} answers were cut off at {max_tokens:,} tokens and "
                "aren't used."
            )
        return found

    def question(self, messages: list[dict], right: str | None, more: dict) -> Question:
        """In the model's chat format, up to where it answers."""
        tokens = _render(self.tokenizer, messages, True, self.plan.template)
        return Question(tokens, messages, right, more)

    def write(self, questions: list[Question], count: int, seed: int) -> list[list[Try]]:
        """The model's own answers as it is now, ``count`` to each question. Every idle Mac that has
        room for the model helps. ``seed``: the same ones again after a break. 0 is for checking."""
        r = self.recipe
        most, top_p = r.rollout_max_response_len, r.rollout_top_p
        if seed == 0:
            most, top_p = min(r.eval_max_response_len, most), r.eval_top_p
        params = tinker.SamplingParams(
            max_tokens=most,
            temperature=r.rollout_temperature,
            top_p=top_p,
            stop=r.rollout_stop_token_ids,
        )
        sampler = self.client.save_weights_and_get_sampling_client().result()
        asked = []
        for number, question in enumerate(questions):
            own = random.Random(f"{self.plan.seed} {seed} {number}").getrandbits(31)
            prompt = tinker.ModelInput.from_ints(question.tokens)
            asked.append(sampler.sample(prompt, count, params.model_copy(update={"seed": own})))
        return [[Try.of(self.tokenizer, one) for one in a.result().sequences] for a in asked]

    def scored(
        self, function: Scoring, questions: list[Question], tries: list[list[Try]]
    ) -> list[list[float]]:
        """The reward of each try, by your function."""
        if self.scorer is None:
            self.scorer = Scorer(function, self.recipe)
        try:
            return self.scorer(questions, tries, self.tokenizer)
        except ScoringFailed as e:
            raise CannotGoOn(str(e)) from e

    def once(self, name: str, make: Callable[[], Any]) -> Any:
        """Made once, and kept with the run until it's complete: after a break it's there."""
        path = self.run.folder / f"once-{name}.json"
        if not path.exists():
            process.write_json(path, make())
        return json.loads(path.read_text())

    def report(self, **numbers: Any) -> None:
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
        self._show(numbers)
        if "reward" in numbers:  # the loss is known without being told
            self.report(numbers={"reward": numbers["reward"]})

    def tell(self, numbers: dict[str, float]) -> None:
        """Shows numbers of any name: in the app, the log and the run's metrics."""
        self._show(numbers)
        # The held-out loss has its own line there.
        if others := {name: n for name, n in numbers.items() if name != "eval/loss"}:
            self.report(numbers=others)

    def _show(self, numbers: dict[str, float]) -> None:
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
        self.in_a_pass = None
        if self.plan.epochs:
            self.in_a_pass = len(self.examples) // self.plan.batch * self.plan.parts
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
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        found, left_out, nothing = [], 0, 0
        most = self.longest()
        if self.recipe.from_answers:
            most -= self.recipe.rollout_max_response_len
        for number, row in enumerate(self.recipe.rows(self, path.stem, rows), start=1):
            try:
                example = self.recipe.prepare(self, row)
            except Exception as e:  # the chat format's own code says what it can't take
                raise CannotGoOn(f"example {number}: {e}") from None
            if example is None:
                nothing += 1
                continue
            parts = [example] if isinstance(example, Example | Question) else example
            if any(len(part.tokens) > most for part in parts):
                left_out += 1
            else:
                found.append(example)
        if nothing:
            print(f"Left out of {name}, with nothing to learn from: {nothing:,}")
        if left_out:
            print(
                f"{left_out:,} of {left_out + len(found):,} examples in {name} are longer than "
                f"{most:,} tokens. They were left out."
            )
        return found

    def longest(self) -> int:
        """Tokens in an example, on whichever Mac this comes to."""
        listed = RestClient().get_server_capabilities().result().supported_models
        known = {m.model_name: m.max_context_length for m in listed}
        return known.get(self.model) or models.ANYWHERE

    # The Mac

    def open(self) -> tinker.TrainingClient:
        state = self.run.state
        step = state["step"] if state else self.plan.start or 0
        about = {
            "training_run_id": self.run.training_run_id,
            "attempt": self.attempt,
            "steps": self.steps,
            "examples": len(self.examples),
            "step": step,
        }
        self.leave("interrupted", AGAIN)
        self.service = ServiceClient(
            user_metadata={k: str(v) for k, v in about.items()},
            display_name=self.name,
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

    def leave(self, how: str, why: str | None = None) -> None:
        service, self.service = self.service, None
        if service is not None:
            with contextlib.suppress(tinker.TinkerError, TimeoutError):
                service.close(how, why).result(timeout=ENDING_S)

    # Training

    def train(self) -> None:
        began = self.run.state is not None

        def work() -> None:
            nonlocal began
            self.client = self.open()
            self.has_mac = True
            if began:
                print(f"carrying on after step {self.step}")
            began = True
            self.go()

        self.through(work, lambda: self.step, "step", began)

    def through(
        self, work: Callable[[], None], done: Callable[[], int], what: str, began: bool = False
    ) -> None:
        """Does ``work`` until it's through, whatever comes between. Each time it goes on where it
        was, and says with ``has_mac`` that it got one: before that, a reason not to start is the
        answer."""
        tries, fails, best, since = 0, 0, -1, time.time()
        while True:
            self.has_mac = False
            try:
                return work()
            except tinker.TinkerError as e:
                why = in_words(e)
            if STOPPED in why:
                raise Stopped(why)
            if done() > best:
                tries, fails, best, since = 0, 0, done(), time.time()
            tries += self.has_mac
            began = began or self.has_mac
            if not began or KEPT in why or tries >= NO_FURTHER:
                raise CannotGoOn(why)
            if time.time() - since > KEPT_FOR_S:
                raise CannotGoOn(f"{why} {KEPT}")
            self.say(f"waiting to carry on after {what} {done()}", why)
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

    def say(self, what: str, why: str = "", quiet: bool = False) -> None:
        self.run.framework_status = what
        self.run.write()
        if not quiet:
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
        training.leave(how, run.error_message)
        if how != "success":
            run_module.tell_postlab(run.training_run_id, over=how, why=run.error_message)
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
