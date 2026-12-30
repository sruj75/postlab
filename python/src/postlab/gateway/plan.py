"""Which Macs train a run, and which layers each has (SPEC-shared-batches, SPEC-split-model).

One function without a network. First the model has to fit. The script's batch is never changed.
Then it's about time: a Mac only takes part if every step gets faster with it. Several Macs with all the
layers share the batches, Macs with some of them split the model, and overlaps do both.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass, field

Layers = tuple[int, int]  # from the first, up to but not with the second

WORTH_IT = 1.25  # times as fast as one Mac, or it isn't started at all
FASTER = 1.02  # a further Mac makes at least this difference
LATENCY_S = 0.05  # from one Mac to another
# What a Mac needs, by the engine's own rule: the model's weights x 1.5, and 0.5 GB.
FACTOR, EXTRA_GB = 1.5, 0.5
MOST_SETS = 3000  # of Macs that are compared


@dataclass(frozen=True)
class Mac:
    id: str
    room_gb: float
    speed: float  # tokens a second if it had the whole model
    link: float = math.inf  # bytes a second to other Macs, one way


@dataclass(frozen=True)
class Work:
    """The model, and one step of the script."""

    layers: int
    layer_gb: float
    words_gb: float  # what turns words into numbers. The same again to turn them back
    tied: bool  # unless a Mac that has both ends needs it only once
    adapter_bytes: float  # of all layers
    across_bytes: float  # for each token, from one layer to the next
    tokens: int  # in a step
    groups: int  # that a step is cut into

    def gb(self, layers: Layers) -> float:
        first, last = layers[0] == 0, layers[1] == self.layers
        ends = first + last - (first and last and self.tied)
        return (layers[1] - layers[0]) * self.layer_gb + ends * self.words_gb

    def fits(self, mac: Mac, layers: Layers) -> bool:
        return self.gb(layers) * FACTOR + EXTRA_GB <= mac.room_gb

    @property
    def whole(self) -> Layers:
        return 0, self.layers


@dataclass(frozen=True)
class Plan:
    holds: dict[str, Layers] = field(default_factory=dict)  # by the Mac's ID. Empty: it can't be
    seconds: float = math.inf  # of a step
    alone_s: float = math.inf  # on the one Mac that has it, or the fastest that could
    why: str = ""  # why no more Macs, in words for the run's page

    @property
    def gain(self) -> float:
        return self.alone_s / self.seconds if self.holds else 0.0


def plan(macs: list[Mac], work: Work, has: str | None = None) -> Plan:
    """``has``: the Mac that has the run already, which stays."""
    whole = [m for m in macs if work.fits(m, work.whole)]
    return _shared(whole, work, has) if whole else _split(macs, work)


# Everybody has all layers


def _shared(macs: list[Mac], work: Work, has: str | None) -> Plan:
    first = next((m for m in macs if m.id == has), None) or max(macs, key=lambda m: m.speed)
    alone, best = _computing_s([first], work), [first]
    seconds = alone
    # A slow connection holds everybody up, so each speed of connection is tried as the slowest.
    for slowest in sorted({m.link for m in macs}, reverse=True):
        others = [m for m in macs if m is not first and m.link >= slowest]
        others.sort(key=lambda m: -m.speed)
        ways = [[first, *others[:n]] for n in range(len(others) + 1)]
        took = [_shared_s(way, work) for way in ways]
        fewest = next(i for i, s in enumerate(took) if s <= min(took) * FASTER)
        if took[fewest] * FASTER < seconds:
            best, seconds = ways[fewest], took[fewest]
    if alone / seconds < WORTH_IT:
        return Plan({first.id: work.whole}, alone, alone, _why_alone(macs, first, work, alone))
    left = [m for m in macs if m not in best]
    why = "Another Mac would make each step slower: it takes too long to pass the results on."
    return Plan({m.id: work.whole for m in best}, seconds, alone, why if left else "")


def _why_alone(macs: list[Mac], first: Mac, work: Work, alone: float) -> str:
    if len(macs) == 1:
        return ""
    if work.groups < 2:
        return "Each step is too small to be shared."
    passing = min(_ring_s([first, m], work.adapter_bytes) for m in macs if m is not first)
    if passing > alone / 2:
        return (
            f"A second Mac wouldn't help: a step takes {_said(alone)}, and passing the results on "
            f"would take {_said(passing)}. With bigger batches it would."
        )
    return "A second Mac would make too little difference."


def _said(seconds: float) -> str:
    return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"


def _shared_s(macs: list[Mac], work: Work) -> float:
    return _computing_s(macs, work) + _ring_s(macs, work.adapter_bytes)


def _computing_s(macs: list[Mac], work: Work) -> float:
    """Whoever is done first takes the next group."""
    each = work.tokens / work.groups
    free = [(each / m.speed, i) for i, m in enumerate(macs)]
    heapq.heapify(free)
    end = 0.0
    for _ in range(work.groups):
        done, i = free[0]
        end = max(end, done)
        heapq.heapreplace(free, (done + each / macs[i].speed, i))
    return end


def _ring_s(macs: list[Mac], size: float) -> float:
    """Each Mac sends the next one nearly everything twice, all at the same time."""
    n = len(macs)
    if n < 2:
        return 0.0
    return 2 * (n - 1) * (size / n / min(m.link for m in macs) + LATENCY_S)


# No Mac has room for all of it


def _split(macs: list[Mac], work: Work) -> Plan:
    for count in range(2, len(macs) + 1):
        by_room = sorted(macs, key=lambda m: -m.room_gb)
        sets = itertools.islice(itertools.combinations(by_room, count), MOST_SETS)
        found = [p for some in sets if (p := _divide(some, work))]
        if found:
            best = min(found, key=lambda held: _split_s(held, work))
            return _more_hands(best, macs, work)
    room = sum(max(m.room_gb - EXTRA_GB, 0) / FACTOR for m in macs)
    need = work.gb(work.whole)
    why = f"It needs {need:.0f} GB, and all Macs together have room for {room:.0f} GB."
    return Plan(why=why)


Held = list[tuple[Mac, Layers]]  # by their first layer


def _divide(macs: tuple[Mac, ...], work: Work) -> Held | None:
    """All layers, once. Each Mac gets as many as its speed deserves and its memory holds."""
    best = None
    for first, last in itertools.permutations(macs, 2):
        order = [first, *(m for m in macs if m not in (first, last)), last]
        counts = _counts(order, work)
        if counts is None:
            continue
        ends = list(itertools.accumulate(counts, initial=0))
        held = [(m, (ends[i], ends[i + 1])) for i, m in enumerate(order)]
        if best is None or _split_s(held, work) < _split_s(best, work):
            best = held
    return best


def _counts(order: list[Mac], work: Work) -> list[int] | None:
    most = []
    for i, mac in enumerate(order):
        ends = work.words_gb if i in (0, len(order) - 1) else 0.0
        room = (mac.room_gb - EXTRA_GB) / FACTOR - ends
        most.append(math.floor(room / work.layer_gb + 1e-9))
    if min(most) < 1 or sum(most) < work.layers:
        return None
    counts = [1] * len(order)
    for _ in range(work.layers - len(order)):
        i = min(
            (i for i in range(len(order)) if counts[i] < most[i]),
            key=lambda i: (counts[i] + 1) / order[i].speed,
        )
        counts[i] += 1
    return counts if sum(counts) == work.layers else None


def _split_s(held: Held, work: Work) -> float:
    """Several groups are under way at once, so the slowest Mac or connection sets the pace. The
    first group has to go all the way before that."""
    links = [min(a.link, b.link) for (a, _), (b, _) in _neighbours(held)]
    slowest_link = min(links, default=math.inf)
    pace = min(_pace(held, work), slowest_link / work.across_bytes)
    each = work.tokens / work.groups
    once = sum((b - a) / work.layers / m.speed for m, (a, b) in _once(held, work))
    crossing = 2 * len(_edges(held)) * (each * work.across_bytes / slowest_link + LATENCY_S)
    return (work.tokens - each) / pace + each * once + crossing + _rings_s(held, work)


def _neighbours(held: Held) -> list[tuple[tuple[Mac, Layers], tuple[Mac, Layers]]]:
    return [(a, b) for a in held for b in held if a[1][0] < b[1][0] <= a[1][1] < b[1][1]]


def _edges(held: Held) -> list[int]:
    return sorted({at for _, layers in held for at in layers})[1:-1]


def _once(held: Held, work: Work) -> Held:
    """One way through all layers, with as few Macs as possible."""
    at, way = 0, []
    while at < work.layers:
        mac, layers = max((h for h in held if h[1][0] <= at < h[1][1]), key=lambda h: h[1][1])
        way.append((mac, (at, layers[1])))
        at = layers[1]
    return way


def _pace(held: Held, work: Work) -> float:
    """Tokens a second, if every Mac always has something to do: the layers from any one to any
    other can't go faster than all Macs that have some of them."""
    marks = [0, *_edges(held), work.layers]
    return min(
        sum(m.speed * work.layers for m, (x, y) in held if x < b and y > a) / (b - a)
        for a, b in itertools.combinations(marks, 2)
    )


def _rings_s(held: Held, work: Work) -> float:
    """Layers that several Macs have: their gradients are added up. All rings at the same time."""
    marks, longest = [0, *_edges(held), work.layers], 0.0
    for a, b in itertools.pairwise(marks):
        macs = [m for m, (x, y) in held if x <= a and y >= b]
        longest = max(longest, _ring_s(macs, work.adapter_bytes * (b - a) / work.layers))
    return longest


def _more_hands(held: Held, macs: list[Mac], work: Work) -> Plan:
    """Macs that are left take some layers too, where that makes a step faster."""
    base = _split_s(held, work)
    now, left = base, [m for m in macs if m not in [h for h, _ in held]]
    while left:
        better = None
        for mac in left:
            for layers in _that_fit(mac, work):
                then = _split_s([*held, (mac, layers)], work)
                if then * FASTER < (better[0] if better else now):
                    better = then, mac, layers
        if better is None:
            break
        now, mac, layers = better
        held = [*held, (mac, layers)]
        left.remove(mac)
    why = "Another Mac wouldn't make the steps faster." if left else ""
    held = sorted(held, key=lambda h: h[1])
    return Plan({m.id: layers for m, layers in held}, now, base, why)


def _that_fit(mac: Mac, work: Work) -> list[Layers]:
    """The longest stretches it has room for, from each layer on."""
    found: list[Layers] = []
    for first in range(work.layers):
        last = next((b for b in range(work.layers, first, -1) if work.fits(mac, (first, b))), None)
        if last is not None and (not found or last > found[-1][1]):
            found.append((first, last))
    return found
