"""Chat: learns to answer like your examples."""

from __future__ import annotations

from typing import ClassVar

from postlab.recipes import Example, Job, Recipe, chats, datum, one_chat, settings, shuffled


@settings
class Chat(Recipe):
    """Learns to answer like your examples."""

    brings: ClassVar[str] = "Conversations, or questions with answers"
    takes = staticmethod(chats)  # how your data is read
    usual: ClassVar[dict[str, dict]] = {  # what a setting is if you leave it out: "" is any model
        "": {"num_epoch": 1, "global_batch_size": 4, "lr": 1e-4},
    }

    num_epoch: int | None = None
    num_rollout: int | None = None  # steps, instead of whole passes over the data
    global_batch_size: int | None = None
    lr: float | None = None
    hold_back: int | None = None  # examples kept out of training: a tenth, at most 100

    def prepare(self, job: Job, chat: list[dict]) -> Example | None:
        """One of your examples as tokens. Only the assistant's words count."""
        return one_chat(job, chat)

    def train(self, job: Job) -> None:
        """The loop. After a break it's called again, and ``job.step`` is where it was."""
        if job.at_start:
            self.check(job)
        while job.step < job.steps:
            batch = [job.examples[i] for i in self.picks(job)]
            lr = job.lr()
            learned = job.client.forward_backward(self.weighed(batch), "cross_entropy")
            changed = job.client.optim_step(job.adam(lr))
            loss = learned.result().metrics["loss:sum"]
            changed.result()
            job.count(loss=loss, lr=lr)
            if job.time_to_check:
                self.check(job)
            job.save_if_due()

    def picks(self, job: Job) -> list[int]:
        """Which examples the next step takes. Each pass has all of them, in another order."""
        batch, count = job.plan.batch, len(job.examples)
        first = job.step * batch
        places = (divmod(i, count) for i in range(first, first + batch))
        return [shuffled(count, job.plan, number)[at] for number, at in places]

    def weighed(self, examples: list[Example]) -> list:
        """The loss is the mean over all tokens that count, so a long answer counts for more."""
        total = sum(sum(e.counts) for e in examples)
        return [datum(e, [c / total for c in e.counts]) for e in examples]

    def check(self, job: Job) -> None:
        """The loss on examples that are never trained on."""
        if job.held_back:
            loss, _ = job.look(self.weighed(job.held_back))
            job.tell({"eval/loss": loss})
