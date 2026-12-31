"""Teacher: learns to answer like a stronger model, or like itself with a long prompt."""

from __future__ import annotations

from typing import ClassVar

from postlab import _types as types
from postlab.recipes import (
    ConfigError,
    Example,
    Job,
    Recipe,
    datum,
    known_model,
    one_chat,
    questions,
    settings,
    shuffled,
)


@settings
class Teacher(Recipe):
    """A teacher answers your questions, and your model learns to do the same without it."""

    brings: ClassVar[str] = "Your questions, and a stronger model or a long prompt"
    needs: ClassVar[str] = 'prompt="You answer in one short, friendly sentence."'
    takes = staticmethod(questions)  # how your data is read
    usual: ClassVar[dict[str, dict]] = {  # what a setting is if you leave it out: "" is any model
        "": {"num_epoch": 1, "global_batch_size": 4, "lr": 1e-4},
    }

    teacher: str | None = None  # a model. None: the one that learns, before it learned anything
    prompt: str = ""  # what only the teacher is told
    temperature: float = 0.7  # how freely it answers
    max_tokens: int = 512  # a longer answer isn't used
    num_epoch: int | None = None
    num_rollout: int | None = None  # steps, instead of whole passes over the data
    global_batch_size: int | None = None
    lr: float | None = None
    hold_back: int | None = None  # questions kept out of training: a tenth, at most 100

    def validate(self) -> None:
        if not self.teacher and not self.prompt:
            raise ConfigError("Teacher needs a teacher (a model), or a prompt, or both.")
        if self.teacher:
            known_model(self.teacher)
        if not 0 < self.max_tokens <= types.MOST_NEW_TOKENS:
            raise ConfigError(f"max_tokens can be from 1 to {types.MOST_NEW_TOKENS:,}.")

    def rows(self, job: Job, name: str, questions: list[list[dict]]) -> list[list[dict]]:
        """Each question with the teacher's answer. It's asked once, also after a break."""
        told = [{"role": "system", "content": self.prompt}] if self.prompt else []
        answers = job.ask(
            self.teacher or job.model,
            [told + question for question in questions],
            name=name,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            template={"enable_thinking": False},  # only the answer is learned, not how it came
        )
        return [
            [*question, {"role": "assistant", "content": answer}]
            for question, answer in zip(questions, answers, strict=True)
            if answer
        ]

    def prepare(self, job: Job, chat: list[dict]) -> Example | None:
        """One of your examples as tokens. Only the assistant's words count."""
        return one_chat(job, chat)

    def train(self, job: Job) -> None:
        """The loop. After a break it's called again, and ``job.step`` is where it was."""
        if job.at_start:
            self.check(job)
        while job.step < job.steps:
            batch = [job.examples[i] for i in self.picks(job, job.step)]
            lr = job.lr()
            learned = job.client.forward_backward(self.weighed(batch), "cross_entropy")
            changed = job.client.optim_step(job.adam(lr))
            loss = learned.result().metrics["loss:sum"]
            changed.result()
            job.count(loss=loss, lr=lr)
            if job.time_to_check:
                self.check(job)
            job.save_if_due()

    def picks(self, job: Job, step: int) -> list[int]:
        """Which examples this step takes. Each pass has all of them, in another order."""
        batch, count = job.plan.batch, len(job.examples)
        places = (divmod(i, count) for i in range(step * batch, (step + 1) * batch))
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
