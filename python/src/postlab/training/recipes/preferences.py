"""Preferences: learns which answers people prefer."""

from __future__ import annotations

import math
from typing import ClassVar

from postlab.recipes import Example, Job, Recipe, datum, one_chat, pairs, settings, shuffled

Pair = tuple[Example, Example]  # the better answer, and the worse one


@settings
class Preferences(Recipe):
    """Learns which answers people prefer."""

    brings: ClassVar[str] = "Pairs of a better and a worse answer"
    takes = staticmethod(pairs)  # how your data is read
    usual: ClassVar[dict[str, dict]] = {  # what a setting is if you leave it out: "" is any model
        "": {"num_epoch": 1, "global_batch_size": 4, "lr": 1e-4},
    }

    num_epoch: int | None = None
    num_rollout: int | None = None  # steps, instead of whole passes over the data
    global_batch_size: int | None = None  # pairs in a step
    lr: float | None = None
    hold_back: int | None = None  # pairs kept out of training: a tenth, at most 100
    beta: float = 0.1  # higher: stays closer to the model it began as

    def prepare(self, job: Job, pair: dict[str, list[dict]]) -> Pair | None:
        """One of your pairs as tokens. Only the assistant's words count."""
        better, worse = one_chat(job, pair["better"]), one_chat(job, pair["worse"])
        return (better, worse) if better and worse and better != worse else None

    def train(self, job: Job) -> None:
        """The loop. After a break it's called again, and ``job.step`` is where it was."""
        # What the model thought before it learned anything: it's compared with that.
        before = job.once("before", lambda: self.before(job))
        if job.at_start:
            self.check(job, before["held_back"])
        while job.step < job.steps:
            picks = self.picks(job, job.step)
            batch = [job.examples[i] for i in picks]
            moved = self.moved(self.leads(job, batch), [before["trained"][str(i)] for i in picks])
            loss = sum(self.loss(m) for m in moved) / len(moved)
            job.report(loss=loss)
            lr = job.lr()
            learned = job.client.forward_backward(self.pushed(batch, moved), "cross_entropy")
            changed = job.client.optim_step(job.adam(lr))
            learned.result()
            changed.result()
            job.count(loss=loss, lr=lr)
            if job.time_to_check:
                self.check(job, before["held_back"])
            job.save_if_due()

    def picks(self, job: Job, step: int) -> list[int]:
        """Which pairs this step takes. Each pass has all of them, in another order."""
        batch, count = job.plan.batch, len(job.examples)
        places = (divmod(i, count) for i in range(step * batch, (step + 1) * batch))
        return [shuffled(count, job.plan, number)[at] for number, at in places]

    def leads(self, job: Job, some: list[Pair]) -> list[float]:
        """How much likelier each better answer is than the worse one, as a logarithm."""
        examples = [e for pair in some for e in pair]
        _, likely = job.look([datum(e, e.counts) for e in examples])
        sums = [
            sum(x * c for x, c in zip(found, e.counts, strict=True))
            for found, e in zip(likely, examples, strict=True)
        ]
        return [better - worse for better, worse in zip(sums[::2], sums[1::2], strict=True)]

    def before(self, job: Job) -> dict:
        needed = sorted({i for step in range(job.step, job.steps) for i in self.picks(job, step)})
        leads = self.leads(job, [job.examples[i] for i in needed])
        trained = dict(zip(map(str, needed), leads, strict=True))
        return {"trained": trained, "held_back": self.leads(job, job.held_back)}

    def moved(self, leads: list[float], before: list[float]) -> list[float]:
        return [self.beta * (now - then) for now, then in zip(leads, before, strict=True)]

    def loss(self, moved: float) -> float:
        """Direct preference optimization: -log sigmoid(moved)."""
        return max(-moved, 0.0) + math.log1p(math.exp(-abs(moved)))

    def pushed(self, batch: list[Pair], moved: list[float]) -> list:
        """The loss's own gradient: better answers up and worse ones down, by how far each pair
        still has to go."""
        data = []
        for (better, worse), m in zip(batch, moved, strict=True):
            push = self.beta / (1 + math.exp(min(m, 700.0))) / len(batch)
            data.append(datum(better, [push * c for c in better.counts]))
            data.append(datum(worse, [-push * c for c in worse.counts]))
        return data

    def check(self, job: Job, before: list[float]) -> None:
        """On pairs that are never trained on: the loss, how often the better answer is the likelier
        one, and how often it gained on the worse one."""
        if not job.held_back:
            return
        leads = self.leads(job, job.held_back)
        moved = self.moved(leads, before)
        loss = sum(map(self.loss, moved)) / len(moved)
        better, gained = (sum(x > 0 for x in some) / len(leads) for some in (leads, moved))
        job.report(held_out=loss)
        job.tell({"eval/loss": loss, "eval/better": better, "eval/gained": gained})
