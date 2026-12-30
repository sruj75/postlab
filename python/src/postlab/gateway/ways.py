"""Which Macs a group of examples goes through, and how long a whole step takes that way. The team
hands out its groups with ``that_start``, and the planner tries a plan out with the same one before
anybody loads anything."""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

Layers = tuple[int, int]
FORWARD = 0.35  # of a group's work. The rest is on the way back


class OnTheWay(Protocol):
    """What there is to know of a Mac here: ``team.Hand``, or one that's only tried out."""

    speed: float | None  # layers x tokens a second
    free_at: float  # when it will have done what it has
    under_way: int  # groups


H = TypeVar("H", bound=OnTheWay)
Way = tuple[tuple[H, Layers], ...]
Stretches = Sequence[tuple[Layers, Sequence[H]]]


def stretches_of(held: Sequence[tuple[H, Layers]], count: int) -> list[tuple[Layers, list[H]]]:
    """Layers in a row that the same Macs have."""
    ends = {at for _, layers in held for at in layers} | {0, count}
    return [
        ((a, b), [h for h, (x, y) in held if x <= a and b <= y])
        for a, b in itertools.pairwise(sorted(ends))
    ]


def that_start(
    stretches: Stretches,
    now: float,
    todo: Sequence[float],
    usual: float,
    most: int,
    cross_s: Callable[[H, H, float], float],
) -> list[tuple[int, Way]]:
    """Which of the groups ``todo`` (tokens in each) start now, and their ways. The others wait.
    A group may be done sooner if it waits for a fast Mac. Those after it count that in, so a slow
    one that's free gets the first of them for which the wait would be too long. ``most``: groups
    that a Mac may have at a time."""
    hands = {hand: hand.free_at for _, some in stretches for hand in some}
    room, found = {hand: most - hand.under_way for hand in hands}, []
    try:
        for i, tokens in enumerate(todo):
            if any(all(room[h] <= 0 for h in some) for _, some in stretches):
                break
            way = quickest_way(stretches, now, tokens, usual, cross_s)
            if all(room[hand] > 0 for hand, _ in way):
                found.append((i, way))
                for hand, _ in way:
                    room[hand] -= 1
            for hand, (a, b) in way:
                hand.free_at = max(hand.free_at, now) + tokens * (b - a) / (hand.speed or usual)
    finally:
        for hand, at in hands.items():
            hand.free_at = at
    return found


def quickest_way(
    stretches: Stretches,
    now: float,
    tokens: float,
    usual: float,
    cross_s: Callable[[H, H, float], float],
) -> Way:
    """The one on which this group is done first. It comes to each Mac only once. ``usual``: the
    speed of one that nobody knows."""
    ways: dict[H, tuple[float, Way]] = {}
    for n, (layers, hands) in enumerate(stretches):
        work, then = tokens * (layers[1] - layers[0]), {}
        for hand in hands:
            took, best = work / (hand.speed or usual), None
            if n == 0:
                best = max(hand.free_at, now) + took, ((hand, layers),)
            for last, (at, way) in ways.items():
                if last is hand:  # goes on there: nothing has to be sent
                    found = at + took, (*way[:-1], (hand, (way[-1][1][0], layers[1])))
                elif any(h is hand for h, _ in way):
                    continue
                else:
                    came = at + cross_s(last, hand, tokens)
                    found = max(hand.free_at, came) + took, (*way, (hand, layers))
                if best is None or (found[0], len(found[1])) < (best[0], len(best[1])):
                    best = found
            if best is not None:
                then[hand] = best
        ways = then
    if not ways:  # each of those comes back to a Mac. This one doesn't
        return _straight(stretches)
    return min(ways.values(), key=lambda w: (w[0], len(w[1]), sum(h.under_way for h, _ in w[1])))[1]


def _straight(stretches: Stretches) -> Way:
    """With each Mac as far as its layers go."""
    way, n = [], 0
    while n < len(stretches):

        def last(hand: H, n: int = n) -> int:
            return next(
                (i for i in range(n, len(stretches)) if hand not in stretches[i][1]), len(stretches)
            )

        hand = max(stretches[n][1], key=last)
        end = last(hand)
        way.append((hand, (stretches[n][0][0], stretches[end - 1][0][1])))
        n = end
    return tuple(way)


@dataclass(eq=False)
class Tried:
    speed: float
    link: float  # bytes a second to the others
    free_at: float = 0.0
    under_way: int = 0
    busy_until: float = 0.0
    sends_until: float = 0.0


def step_takes(
    held: Sequence[tuple[Tried, Layers]],
    count: int,
    tokens: int,
    groups: int,
    across: float,
    latency_s: float,
) -> float:
    """Seconds until all groups went forward and back. ``across``: bytes for each token from one
    layer to the next."""
    each, stretches = tokens / groups, stretches_of(held, count)
    most = len(stretches) + 1 if len(stretches) > 1 else 1

    def cross_s(a: Tried, b: Tried, tokens: float) -> float:
        return tokens * across / min(a.link, b.link) + latency_s

    now, left, number, events = 0.0, groups, itertools.count(), []

    def comes(at: float, way: Way, i: int, back: bool) -> None:
        heapq.heappush(events, (at, next(number), way, i, back))

    freed = True
    while left or events:
        for _, way in (
            that_start(stretches, now, [each] * left, 1.0, most, cross_s) if freed else ()
        ):
            left -= 1
            for hand, (a, b) in way:
                hand.under_way += 1
                hand.free_at = max(hand.free_at, now) + each * (b - a) / hand.speed
            comes(now, way, 0, False)
        now, _, way, i, back = heapq.heappop(events)
        freed = i < 0
        if freed:  # it's through
            for hand, _ in way:
                hand.under_way -= 1
                if hand.under_way == 0:
                    hand.free_at = 0.0
            continue
        hand, (a, b) = way[i]
        share = 1 - FORWARD if back else FORWARD
        done = hand.busy_until = max(hand.busy_until, now) + share * each * (b - a) / hand.speed
        if not back and i == len(way) - 1:
            comes(done, way, i, True)
            continue
        i += -1 if back else 1
        if i >= 0:
            other = way[i][0]
            sending = each * across / min(hand.link, other.link)
            done = hand.sends_until = max(hand.sends_until, done) + sending
            done += latency_s
        comes(done, way, i, back)
    return now
