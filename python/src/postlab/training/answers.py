"""What the recipes need that learn from their own answers: a question, a try at it, and how good
that was. Scoring happens on this Mac, whoever wrote the answer (SPEC-rl)."""

from __future__ import annotations

import asyncio
import inspect
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from types import SimpleNamespace
from typing import Any

import tinker


@dataclass(frozen=True)
class Question:
    tokens: list[int]  # in the model's chat format, up to where it answers
    messages: list[dict[str, str]]
    right: str | None = None  # the known answer
    more: dict[str, Any] = field(default_factory=dict)  # what else is in its row


@dataclass(frozen=True)
class Try:
    """One answer of the model."""

    tokens: list[int]
    likely: list[float]  # the logarithm of how likely each token was, when it was written
    text: str
    ended: bool  # by itself, not because it got too long

    @classmethod
    def of(cls, tokenizer: Any, written: Any) -> Try:
        text = tokenizer.decode(written.tokens, skip_special_tokens=True).strip()
        ended = str(written.stop_reason) != "length"
        return cls(list(written.tokens), list(written.logprobs), text, ended)


def learned_from(question: Question, one: Try, push: float) -> tinker.Datum:
    """What's sent to learn from it. ``push``: up if it's more than 0, and down if it's less."""
    tokens, before = question.tokens + one.tokens, len(question.tokens) - 1
    inputs = {
        "target_tokens": ("int64", tokens[1:]),
        "logprobs": ("float32", [0.0] * before + one.likely),
        "advantages": ("float32", [0.0] * before + [push] * len(one.tokens)),
    }
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={
            name: tinker.TensorData(data=data, dtype=dtype, shape=[len(data)])
            for name, (dtype, data) in inputs.items()
        },
    )


# Is it right?

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:/\d+)?")


def same_answer(said: str, right: str) -> bool:
    """Whether what was said ends in the known answer. Numbers count as numbers, and words however
    they're written. After ``####`` only what follows is the known answer, as in some datasets."""
    if "</think>" in said or "<think>" in said:
        said = said.partition("</think>")[2]
    right = right.rpartition("####")[2].strip()
    number = _number(right)
    if (final := _boxed(said)) is None:
        if number is not None:
            found = _NUMBER.findall(_plain(said))
            final = found[-1] if found else ""
        else:
            final = (said.strip().splitlines() or [""])[-1]
    if number is not None:
        return _number(final) == number
    return bool(_words(right)) and _words(final) == _words(right)


def _boxed(text: str) -> str | None:
    """What's in the last ``\\boxed{…}``. One that isn't closed doesn't count."""
    for start in reversed([m.end() for m in re.finditer(r"\\boxed\s*\{", text)]):
        depth = 1
        for i, c in enumerate(text[start:], start):
            depth += (c == "{") - (c == "}")
            if depth == 0:
                return text[start:i]
    return "" if r"\boxed" in text else None


def _plain(text: str) -> str:
    """Without what's only for looks."""
    text = re.sub(r"\\(?:text|mathrm|mathbf|textbf)\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\[dt]?frac\s*\{(-?\d+)\}\s*\{(\d+)\}", r"\1/\2", text)
    text = re.sub(r"\\[,;!: ]|\\left|\\right|\{,\}", lambda m: "," if m[0] == "{,}" else "", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    return re.sub(r"\\?[$%€£*]", "", text)


def _number(text: str) -> Fraction | None:
    text = _plain(text).strip().rstrip(".")
    try:
        return Fraction(text) if _NUMBER.fullmatch(text) else None
    except ZeroDivisionError:
        return None


def _words(text: str) -> str:
    return " ".join(_plain(text).casefold().split()).strip(" .!\"'")


# Your own scoring


class ScoringFailed(Exception):
    pass


Scoring = Callable[..., Any]  # (args, sample, **kwargs) → a number, or a coroutine of one


class Scorer:
    """Calls your function for each answer, all of a step at once if it's ``async``."""

    def __init__(self, function: Scoring, recipe: Any):
        self.function, self.args = function, SimpleNamespace(**vars(recipe))
        self._loop = asyncio.new_event_loop()  # one for the run: a client in it may live on

    def close(self) -> None:
        self._loop.close()

    def __call__(
        self, questions: list[Question], tries: list[list[Try]], tokenizer: Any
    ) -> list[list[float]]:
        samples, index = [], 0
        for group, (question, some) in enumerate(zip(questions, tries, strict=True)):
            prompt = tokenizer.decode(question.tokens)
            for one in some:
                samples.append(
                    SimpleNamespace(
                        index=index,
                        group_index=group,
                        prompt=prompt,
                        messages=question.messages,
                        label=question.right,
                        metadata=question.more,
                        response=one.text,
                        response_length=len(one.tokens),
                        tokens=question.tokens + one.tokens,
                        rollout_log_probs=one.likely,
                        loss_mask=[1] * len(one.tokens),
                        status="completed" if one.ended else "truncated",
                        reward=None,
                    )
                )
                index += 1
        found = iter(self._loop.run_until_complete(self._all(samples)))
        return [[next(found) for _ in some] for some in tries]

    async def _all(self, samples: list[SimpleNamespace]) -> list[float]:
        return await asyncio.gather(*map(self._one, samples))

    async def _one(self, sample: SimpleNamespace) -> float:
        name = self.function.__name__
        try:
            given = self.function(self.args, sample)
            given = await given if inspect.isawaitable(given) else given
        except Exception as e:
            raise ScoringFailed(f"Your {name} failed: {type(e).__name__}: {e}") from e
        try:
            reward = float(given)
        except (TypeError, ValueError):
            reward = math.nan
        if not math.isfinite(reward):
            raise ScoringFailed(f"Your {name} gave {given}, not a number.")
        return reward
