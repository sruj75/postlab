"""Hands out the answers that a script asks for (SPEC-network). Many are written at the same time,
so what is asked within a moment goes together. An answer depends on its seed and its number only,
so it doesn't matter who writes it, or next to which others.

With several Macs, each gets as much as lets all of them end together, by how fast they were lately
and how long the weights take to get there. One that has nothing left to do writes again what the
slowest still owes.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import math
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from postlab import _types as types
from postlab._client import APIError
from postlab._refused import Refused

GATHER_S = 0.03  # a script sends its questions one by one, but right after another
GATHER_AT_MOST_S = 0.3
MOST_AT_ONCE = 64  # answers in one group: the engine writes no more at the same time
FIRST_TOKENS = 8192  # in a group, before a Mac's speed is known
PROBABLY = (
    1024  # tokens in an answer when the script sets no limit: only to guess how long it takes
)
GROUP_S = 90.0  # about how long a group may take: training waits meanwhile
LOOK_AGAIN_S = 0.25  # whether somebody is late, while there's nothing else to do
AGAIN_IF = 0.7  # written again if that takes less than this share of what the other one needs
NOT_NOW_S = 2.0
DROP_S = 5.0
now = time.monotonic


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
        return PROBABLY if asked is None else asked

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

    def got(self, first: int, response: types.SampleResponse) -> list[types.SampledSequence]:
        """Returns the ones that weren't there yet."""
        if first == 0:
            self.about = response
        new = {i: s for i, s in enumerate(response.sequences, first) if i not in self.found}
        self.found |= new
        if len(self.found) == self.ask.num_samples and not self.done.done():
            whole = [self.found[i] for i in range(self.ask.num_samples)]
            self.done.set_result(self.about.model_copy(update={"sequences": whole}))
        return list(new.values())

    def failed(self, e: BaseException) -> None:
        if not self.done.done():
            self.done.set_exception(e)


Group = list[tuple[Asked, int, int]]  # (whose, the first number, how many)


class Gone(Exception):
    """This Mac writes no more for this run."""


class NotNow(Exception):
    """This Mac couldn't, but may the next time."""


@dataclass(eq=False)
class Writer:
    """A Mac that writes. ``write`` has it write a group with the weights of that sampler, under a
    name. ``drop`` tells it that somebody else has written that one, and returns how fast it was,
    in tokens per second."""

    write: Callable[[Any, list[types.Ask], str], Awaitable[types.AnswersResponse]]
    drop: Callable[[str], Awaitable[float | None]]
    bring_s: Callable[[Any], float] = lambda _: 0.0  # until it has the weights of that sampler
    helps: bool = False  # it doesn't train the run, so the run goes on without it
    speed: float | None = None  # tokens per second, lately
    group: Group | None = None
    name: str = ""  # its group's
    began: float = 0.0
    tokens: float = 0.0  # about how many are in its group
    brings: float = 0.0  # how long it was to take before the first of them
    writing: asyncio.Task | None = None
    dropped: bool = False  # its group: another Mac was faster
    wrote_at: float = field(default_factory=lambda: now())
    pause_s: float = 0.0  # after it couldn't. Longer each time, until it writes again
    back_at: float = 0.0

    def saw(self, tokens: float, seconds: float) -> None:
        lately = tokens / max(seconds, 1e-3)
        self.speed = lately if self.speed is None else 0.5 * self.speed + 0.5 * lately

    @property
    def lasts(self) -> float:
        """For how long it has been writing."""
        return max(now() - self.began - self.brings, 0.0)

    def rate(self, others: float) -> float:
        """Tokens per second, as far as anybody can know by now. ``others``: what's usual here."""
        if self.group is None:
            return self.speed or others
        most = self.tokens / max(self.lasts, 1e-3)  # it would be done if it were faster than that
        return min(self.speed, most) if self.speed else min(others, most)

    def pause(self) -> None:
        self.pause_s = 2 * self.pause_s or NOT_NOW_S
        self.back_at = now() + self.pause_s

    def rest(self) -> float:
        """Seconds until it's done with its group, or its pause. When it should have been long ago:
        as long again as it's late."""
        if self.group is None:
            return max(self.back_at - now(), 0.0)
        if self.speed is None:
            return max(self.lasts, 0.1)
        left = self.tokens / self.speed - (now() - self.began - self.brings)
        return left if left > 0 else -left


# By whom, the answers that nobody else had written yet, all tokens, and in how many seconds
Wrote = Callable[[Writer, list[types.SampledSequence], int, float], None]


class Answers:
    """The questions of one run, and the Macs that answer them."""

    def __init__(
        self, weights: Callable[[Any], Any] = lambda sampler: sampler, wrote: Wrote | None = None
    ) -> None:
        """``weights``: what a sampler means now. One may always mean the newest weights."""
        self._weights, self._wrote = weights, wrote or (lambda *_: None)
        self.waiting: list[Asked] = []
        self.writers: dict[Writer, asyncio.Task] = {}
        self.usual = 1.0  # how much of what they may, answers have lately written
        self._news = asyncio.Event()  # something to write
        self._last = 0.0  # when the newest question came
        self._names = itertools.count(1)

    def join(self, writer: Writer) -> None:
        self.writers[writer] = asyncio.create_task(self._work(writer))
        self._news.set()

    def leave(self, writer: Writer) -> None:
        if (task := self.writers.pop(writer, None)) is not None:
            task.cancel()

    def close(self) -> None:
        for writer in list(self.writers):
            self.leave(writer)

    def left_s(self) -> float:
        """About how long it still takes to write everything that's asked for."""
        self.waiting = [a for a in self.waiting if not a.done.done()]
        busy = [(self._rate(w), w.rest()) for w in self.writers if w.group]
        work = sum(len(a.left) * self._length(a) for a in self.waiting)
        if not busy or not self.waiting:
            return 0.0
        return max(_all_done(work, busy), min(rest for _, rest in busy))

    async def ask(self, sampler: Any, ask: types.Ask) -> types.SampleResponse:
        if ask.sampling_params.seed is None:  # known here, so that any Mac writes the same
            params = ask.sampling_params.model_copy(update={"seed": secrets.randbits(63)})
            ask = ask.model_copy(update={"sampling_params": params})
        done = asyncio.get_running_loop().create_future()
        asked = Asked(sampler, ask, list(range(ask.num_samples)), done)
        self.waiting.append(asked)
        self._last = now()
        self._news.set()
        try:
            return await done
        finally:
            self.waiting = [a for a in self.waiting if a is not asked]

    async def _work(self, writer: Writer) -> None:
        while True:
            await self._something()
            await self._gather()
            group = self._take(writer) or self._again(writer)
            if not group:
                self._news.clear()
                continue
            try:
                out = await self._write(writer, group)
                if out is not None:
                    self._got(writer, group, out)
            except (NotNow, asyncio.CancelledError):
                self._back(group)
                if asyncio.current_task().cancelling():
                    raise  # it leaves. Else only what it waited for was called off
                writer.pause()
                await asyncio.sleep(writer.pause_s)
            except Gone:
                self._back(group)
                self.writers.pop(writer, None)
                return
            except Exception as e:  # also a mistake of ours: else nobody would hear of it
                self._failed(group, e)

    async def _something(self) -> None:
        """Something to do. While others write, it may come from their being late."""
        while not self.waiting:
            await self._news.wait()
            if not self.waiting:
                self._news.clear()
        if not self._news.is_set():
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LOOK_AGAIN_S):
                    await self._news.wait()

    async def _write(self, writer: Writer, group: Group) -> types.AnswersResponse | None:
        """None: another Mac wrote it first."""
        sampler = self._weights(group[0][0].sampler)
        writer.group, writer.began, writer.dropped = group, now(), False
        writer.name = f"g{next(self._names)}"
        writer.tokens = sum(count * self._length(asked) for asked, _, count in group)
        writer.brings = writer.bring_s(sampler)
        parts = [asked.part(first, count) for asked, first, count in group]
        writer.writing = asyncio.create_task(writer.write(sampler, parts, writer.name))
        try:
            return await writer.writing
        except asyncio.CancelledError:
            writer.writing.cancel()
            if not writer.dropped or asyncio.current_task().cancelling():
                raise
            most = writer.tokens / max(writer.lasts, 1e-3)
            rate = None
            with contextlib.suppress(TimeoutError, APIError, Refused):
                async with asyncio.timeout(DROP_S):
                    rate = await writer.drop(writer.name)
            # As it says. Else at most this fast, as it wasn't done by now.
            writer.speed = rate or min(writer.speed or most, most)
            return None
        finally:
            writer.group = writer.writing = None

    def _got(self, writer: Writer, group: Group, out: types.AnswersResponse) -> None:
        tokens = sum(len(s.tokens) for r in out.answers for s in r.sequences)
        took = out.seconds  # as it says: on the way here, answers may wait behind bigger things
        if took is None:
            took = now() - writer.began - writer.brings
        writer.saw(tokens, took)
        writer.wrote_at, writer.pause_s = now(), 0.0
        most = sum(asked.most * count for asked, _, count in group)
        self.usual = 0.5 * self.usual + 0.5 * tokens / max(most, 1)
        new = []
        for (asked, first, _), response in zip(group, out.answers, strict=True):
            new += asked.got(first, response)
        self._wrote(writer, new, tokens, max(took, 0.0))
        for other in self.writers:
            if other.writing is not None and not _owed(other.group):
                other.dropped = True
                other.writing.cancel()

    async def _gather(self) -> None:
        began = now()
        while (at := now()) - began < GATHER_AT_MOST_S:
            if (left := self._last + GATHER_S - at) <= 0:
                return
            await asyncio.sleep(left)

    def _together(self, a: Asked, b: Asked) -> bool:
        return self._weights(a.sampler) is self._weights(b.sampler) and not a.alone

    def _length(self, asked: Asked) -> float:
        """About how many tokens an answer will have."""
        return max(asked.most * self.usual, 1.0)

    def _rate(self, writer: Writer) -> float:
        known = [w.speed for w in self.writers if w.speed]
        return writer.rate(sum(known) / len(known) if known else 1000.0)

    def _take(self, writer: Writer) -> Group:
        """The next answers for this Mac: its share, but no more than it does at once, and all with
        the same weights."""
        todo = [a for a in self.waiting if a.left and not a.done.done()]
        if not todo:
            return []
        first = todo[0]
        same = [first] if first.alone else [a for a in todo if self._together(a, first)]
        share = self._share(writer, same)
        rows, group = 0, []
        tokens = FIRST_TOKENS if writer.speed is None else int(writer.speed * GROUP_S)
        for asked in same:
            longest = max([asked.most, *(a.most for a, _, _ in group)])
            fit = max(1 if not group else 0, min(MOST_AT_ONCE, tokens // max(longest, 1)) - rows)
            fit = min(fit, share - rows)
            taken, asked.left = asked.left[:fit], asked.left[fit:]
            group += [(asked, start, count) for start, count in _stretches(taken)]
            rows += len(taken)
            if fit <= len(taken):
                break
        return group

    def _share(self, writer: Writer, same: list[Asked]) -> int:
        """How many answers, so that all Macs are done at the same time."""
        count = sum(len(a.left) for a in same)
        work = sum(len(a.left) * self._length(a) for a in same)
        each, sampler = work / count, self._weights(same[0].sampler)
        others = [
            (self._rate(w), w.rest() + w.bring_s(sampler)) for w in self.writers if w is not writer
        ]
        if not others:
            return count
        rate, wait = self._rate(writer), writer.bring_s(sampler)
        share = rate * max(_all_done(work, [*others, (rate, wait)]) - wait, 0.0) / each
        # Never more than the others would need for everything: then it's better off without.
        alone = min(rest + each / speed for speed, rest in others)
        without = max(_all_done(work, others), alone)
        worth = int(rate * max(without - wait, 0.0) / each + 1e-6)
        return min(math.ceil(share - 1e-6), worth, count)

    def _again(self, writer: Writer) -> Group:
        """Nothing is left to take, but somebody's group may take longer than it would here."""
        found, most = [], 0.0
        for other in self.writers:
            if other is writer or other.group is None:
                continue
            group = _owed(other.group)
            twice = any(w.group for w in self.writers if w is not other and _shares(w.group, group))
            if not group or twice:
                continue
            tokens = sum(count * self._length(asked) for asked, _, count in group)
            here = writer.bring_s(self._weights(group[0][0].sampler)) + tokens / self._rate(writer)
            if (saves := AGAIN_IF * other.rest() - here) > most:
                found, most = group, saves
        return found

    def _back(self, group: Group) -> None:
        for asked, first, count in group:
            numbers = {*asked.left, *range(first, first + count)} - set(asked.found)
            asked.left = sorted(numbers - self._elsewhere(asked))
        self._news.set()

    def _elsewhere(self, asked: Asked) -> set[int]:
        """What other Macs are writing of it."""
        parts = [part for w in self.writers for part in w.group or [] if part[0] is asked]
        return {n for _, first, count in parts for n in range(first, first + count)}

    def _failed(self, group: Group, e: Exception) -> None:
        whose = {id(asked): asked for asked, _, _ in group}.values()
        alone = isinstance(e, APIError) and (e.status in (413, 422) or e.code == "gpu_failed")
        if len(whose) > 1 and alone:
            # One of them can't be answered, or they're too much together. Each goes alone now.
            for asked in whose:
                asked.alone = True
            self._back(group)
            return
        for asked in whose:
            asked.failed(e)


def _all_done(work: float, macs: list[tuple[float, float]]) -> float:
    """When all of ``work`` is done, if each Mac (its speed, and when it's free) does as much of it
    as lets all of them end together."""
    speed = done = end = 0.0
    for rate, free in sorted(macs, key=lambda m: m[1]):
        if speed and work <= speed * free - done:
            break
        speed, done = speed + rate, done + rate * free
        end = (work + done) / speed
    return end


def _owed(group: Group | None) -> Group:
    """What nobody has written yet of a group."""
    found = []
    for asked, first, count in group or []:
        if not asked.done.done():
            left = [n for n in range(first, first + count) if n not in asked.found]
            found += [(asked, start, many) for start, many in _stretches(left)]
    return found


def _shares(group: Group | None, other: Group) -> bool:
    return any(a is b and x < y + m and y < x + n for a, x, n in group or [] for b, y, m in other)


def _stretches(numbers: list[int]) -> list[tuple[int, int]]:
    """[0, 1, 2, 5] → (0, 3), (5, 1)."""
    found: list[tuple[int, int]] = []
    for n in numbers:
        if found and sum(found[-1]) == n:
            found[-1] = found[-1][0], found[-1][1] + 1
        else:
            found.append((n, 1))
    return found
