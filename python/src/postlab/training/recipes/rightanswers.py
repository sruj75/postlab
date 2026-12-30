"""RightAnswers: tries your questions, checks itself, and learns from what was right."""

from __future__ import annotations

import statistics
from typing import ClassVar

from postlab.recipes import (
    Job,
    Question,
    Recipe,
    Try,
    answered,
    learned_from,
    same_answer,
    settings,
    shuffled,
)


@settings
class RightAnswers(Recipe):
    """Tries your questions, checks itself against the right answers, and improves."""

    brings: ClassVar[str] = "Questions with known answers"
    takes = staticmethod(answered)  # how your data is read
    from_answers: ClassVar[bool] = True  # it learns from its own
    usual: ClassVar[dict[str, dict]] = {  # what a setting is if you leave it out: "" is any model
        "": {"num_rollout": 50, "rollout_batch_size": 16, "lr": 1e-4},
    }

    num_epoch: int | None = None  # whole passes over the questions, instead of steps
    num_rollout: int | None = None  # steps
    rollout_batch_size: int | None = None  # questions in a step
    n_samples_per_prompt: int = 8  # tries at each
    global_batch_size: int | None = None  # how many it learns from at once: all of a step's
    rollout_max_response_len: int = 512  # tokens in an answer
    lr: float | None = None
    hold_back: int | None = None  # questions kept out of training: a tenth, at most 100
    ask: str = "Put your final answer in \\boxed{}."  # what's added to each question
    apply_chat_template_kwargs: dict | str = '{"enable_thinking": false}'

    def prepare(self, job: Job, row: dict) -> Question:
        """One of your questions as tokens."""
        *before, last = row["messages"]
        last = {**last, "content": f"{last['content']}\n\n{self.ask}".strip()}
        return job.question([*before, last], row["answer"], row["more"])

    def score(self, job: Job, questions: list[Question], tries: list[list[Try]]) -> list:
        """The reward of each try: 1 if it's right, and 0 if it isn't."""
        return [
            [float(same_answer(one.text, question.right)) for one in some]
            for question, some in zip(questions, tries, strict=True)
        ]

    def train(self, job: Job) -> None:
        """The loop. After a break it's called again, and ``job.step`` is where it was."""
        if job.at_start:
            self.check(job)
        while job.step < job.steps:
            number = job.step // job.plan.parts
            questions = [job.examples[i] for i in self.picks(job, number)]
            tries = job.write(questions, self.n_samples_per_prompt, seed=number + 1)
            rewards = self.score(job, questions, tries)
            groups = zip(questions, tries, self.advantages(rewards), strict=True)
            learn = [(q, *one) for q, some, each in groups for one in zip(some, each, strict=True)]
            reward = statistics.mean(r for some in rewards for r in some)
            size = len(learn) // job.plan.parts
            for at in range(0, len(learn), size):
                lr = job.lr()
                learned = job.client.forward_backward(
                    self.weighed(learn[at : at + size]), "ppo", self.clip()
                )
                changed = job.client.optim_step(job.adam(lr))
                learned.result()
                changed.result()
                job.count(reward=reward, lr=lr)
            if job.time_to_check:
                self.check(job)
            job.save_if_due()

    def picks(self, job: Job, number: int) -> list[int]:
        """Which questions this step takes. Each pass has all of them, in another order."""
        batch, count = job.plan.batch, len(job.examples)
        places = (divmod(i, count) for i in range(number * batch, (number + 1) * batch))
        return [shuffled(count, job.plan, one)[at] for one, at in places]

    def advantages(self, rewards: list[list[float]]) -> list[list[float]]:
        """How much better each try was than the others at the same question (GRPO)."""
        found = []
        for some in rewards:
            mean, spread = statistics.mean(some), statistics.stdev(some)
            found.append([(reward - mean) / (spread + 1e-6) for reward in some])
        return found

    def weighed(self, learn: list[tuple[Question, Try, float]]) -> list:
        """The loss is the mean over all tries, so a long one counts as much as a short one."""
        data = [learned_from(q, t, a / len(t.tokens) / len(learn)) for q, t, a in learn if a]
        return data or [learned_from(*learn[0])]  # nothing to learn from: still a step

    def clip(self) -> dict[str, float]:
        """How far one step may go."""
        low, high = 1 - self.eps_clip, 1 + self.eps_clip_high
        return {"clip_low_threshold": low, "clip_high_threshold": high}

    def check(self, job: Job) -> None:
        """The average reward on questions that are never trained on."""
        if job.held_back:
            tries = job.write(job.held_back, self.n_samples_per_eval_prompt, seed=0)
            rewards = self.score(job, job.held_back, tries)
            job.tell({"eval/reward": statistics.mean(r for some in rewards for r in some)})
