"""Hands out the answers that a script asks for (SPEC-rl). Many are written at the same time, so
what is asked within a moment goes together. An answer depends on its seed and its number only, so
it doesn't matter who writes it, or next to which others.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from postlab import _types as types
from postlab._client import APIError
from postlab.gateway.wire import Refused

GATHER_S = 0.03  # a script sends its questions one by one, but right after another
GATHER_AT_MOST_S = 0.3
MOST_AT_ONCE = 64  # answers in one group: the engine writes no more at the same time
FIRST_TOKENS = 8192  # in a group, before a Mac's speed is known
GROUP_S = 90.0  # about how long a group may take: training waits meanwhile
MOST_TOKENS = 1024  # in one answer: the engine's MAX_TOKENS


@dataclass(eq=False)
class Asked:
    """One call of the script: some answers to one prompt."""

    sampler: Any
    ask: types.Ask  # its ``num_samples`` are all of them, from number 0
    left: list[int]  # nobody writes these yet
    done: asyncio.Future[types.SampleResponse]
    found: dict[int, types.SampledSequence] = field(default_factory=dict)
    about: types.SampleResponse | None = None  # what was asked about the prompt, with number 0
    alone: bool = False  # its group failed, and it may be why

    @property
    def most(self) -> int:
        asked = self.ask.sampling_params.max_tokens
        return MOST_TOKENS if asked is None else asked

    def part(self, first: int, count: int) -> types.Ask:
        part = self.ask.model_copy(update={"first": first, "num_samples": count})
        if first > 0:  # the prompt is looked at once
            nothing = {
                "prompt_logprobs": False,
                "prompt_top": 0,
                "prompt_targets": None,
                "prompt_others": 0,
            }
            part = part.model_copy(update=nothing)
        return part

    def got(self, first: int, response: types.SampleResponse) -> None:
        if first == 0:
            self.about = response
        for i, answer in enumerate(response.sequences, first):
            self.found.setdefault(i, answer)
        if len(self.found) == self.ask.num_samples and not self.done.done():
            whole = [self.found[i] for i in range(self.ask.num_samples)]
            self.done.set_result(self.about.model_copy(update={"sequences": whole}))

    def failed(self, e: BaseException) -> None:
        if not self.done.done():
            self.done.set_exception(e)


Group = list[tuple[Asked, int, int]]  # (whose, the first number, how many)


@dataclass(eq=False)
class Writer:
    """A Mac that writes. ``write`` has it write a group with the weights of that sampler."""

    write: Callable[[Any, list[types.Ask]], Awaitable[types.AnswersResponse]]
    speed: float | None = None  # tokens per second, lately
    group: Group | None = None

    def saw(self, tokens: int, seconds: float) -> None:
        now = tokens / max(seconds, 1e-3)
        self.speed = now if self.speed is None else 0.5 * self.speed + 0.5 * now

    @property
    def tokens(self) -> int:
        """In one group."""
        return FIRST_TOKENS if self.speed is None else int(self.speed * GROUP_S)


class Answers:
    """The questions of one run, and the Macs that answer them."""

    def __init__(self) -> None:
        self.waiting: list[Asked] = []
        self.writers: dict[Writer, asyncio.Task] = {}
        self._news = asyncio.Event()  # something to write
        self._last = 0.0  # when the newest question came

    def join(self, writer: Writer) -> None:
        self.writers[writer] = asyncio.create_task(self._work(writer))

    def leave(self, writer: Writer) -> None:
        if (task := self.writers.pop(writer, None)) is not None:
            task.cancel()

    def close(self) -> None:
        for writer in list(self.writers):
            self.leave(writer)

    async def ask(self, sampler: Any, ask: types.Ask) -> types.SampleResponse:
        if ask.sampling_params.seed is None:  # known here, so that any Mac writes the same
            params = ask.sampling_params.model_copy(update={"seed": secrets.randbits(63)})
            ask = ask.model_copy(update={"sampling_params": params})
        done = asyncio.get_running_loop().create_future()
        asked = Asked(sampler, ask, list(range(ask.num_samples)), done)
        self.waiting.append(asked)
        self._last = time.monotonic()
        self._news.set()
        try:
            return await done
        finally:
            self.waiting = [a for a in self.waiting if a is not asked]

    async def _work(self, writer: Writer) -> None:
        while True:
            await self._news.wait()
            await self._gather()
            group = self._take(writer)
            if not group:
                self._news.clear()
                continue
            began, writer.group = time.monotonic(), group
            try:
                parts = [asked.part(first, count) for asked, first, count in group]
                out = await writer.write(group[0][0].sampler, parts)
            except asyncio.CancelledError:
                self._back(group)
                raise
            except (APIError, Refused, RuntimeError) as e:
                self._failed(group, e)
            else:
                tokens = sum(len(s.tokens) for r in out.answers for s in r.sequences)
                writer.saw(tokens, time.monotonic() - began)
                for (asked, first, _), response in zip(group, out.answers, strict=True):
                    asked.got(first, response)
            finally:
                writer.group = None

    async def _gather(self) -> None:
        began = time.monotonic()
        while (now := time.monotonic()) - began < GATHER_AT_MOST_S:
            if (left := self._last + GATHER_S - now) <= 0:
                return
            await asyncio.sleep(left)

    def _take(self, writer: Writer) -> Group:
        """The next answers for this Mac: as many as it does at once, all with the same weights."""
        todo = [a for a in self.waiting if a.left and not a.done.done()]
        if not todo:
            return []
        first = todo[0]
        same = [first] if first.alone else [a for a in todo if _together(a, first)]
        rows, tokens, group = 0, writer.tokens, []
        for asked in same:
            longest = max([asked.most, *(a.most for a, _, _ in group)])
            fit = max(1 if not group else 0, min(MOST_AT_ONCE, tokens // max(longest, 1)) - rows)
            taken, asked.left = asked.left[:fit], asked.left[fit:]
            group += [(asked, start, count) for start, count in _stretches(taken)]
            rows += len(taken)
            if fit <= len(taken):
                break
        return group

    def _back(self, group: Group) -> None:
        for asked, first, count in group:
            asked.left = sorted({*asked.left, *range(first, first + count)} - set(asked.found))
        self._news.set()

    def _failed(self, group: Group, e: Exception) -> None:
        whose = {id(asked): asked for asked, _, _ in group}.values()
        if len(whose) > 1 and isinstance(e, APIError) and e.status in (413, 422):
            # One of them can't be answered. Which one shows when each goes alone.
            for asked in whose:
                asked.alone = True
            self._back(group)
            return
        for asked in whose:
            asked.failed(e)


def _together(a: Asked, b: Asked) -> bool:
    return a.sampler is b.sampler and not a.alone


def _stretches(numbers: list[int]) -> list[tuple[int, int]]:
    """[0, 1, 2, 5] → (0, 3), (5, 1)."""
    found: list[tuple[int, int]] = []
    for n in numbers:
        if found and sum(found[-1]) == n:
            found[-1] = found[-1][0], found[-1][1] + 1
        else:
            found.append((n, 1))
    return found
