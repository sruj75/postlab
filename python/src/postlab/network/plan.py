"""Which Macs train a run, and which layers each of them has (SPEC-planner).

One function without a network. The model has to fit, and the script's batch is never changed. Then
the run should be over as early as possible. Macs that all have every layer share the batches, Macs
with some of them split the model, and layers that several have do both: it's one choice.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from postlab.network.ways import Layers, Tried, step_takes

WORTH_IT = 1.25  # times as fast as on one Mac, or it stays on that one
STILL_WORTH_IT = 1.1  # when several do it already
# Each further Mac makes it end so much sooner. With 0.9 no more than 10 equal Macs work together,
# however good their connections are: 10 take 90% of the time that 9 do.
SOONER = 0.9
STAYS = 0.98  # the same for one that takes part already, so that it doesn't come and go
SAME = 1.05  # times as long: then it's about who else is there
LATENCY_S = 0.05  # from one Mac to another
# What it costs a run when a Mac leaves that it needs: 2 minutes until it's given up, and what was
# done since the last copy, which is made every 10 minutes.
NEW_TEAM_S = 2 * 60.0 + 5 * 60.0
# What a Mac needs, by the engine's own rule: the model's weights x 1.5, and 0.5 GB.
FACTOR, EXTRA_GB = 1.5, 0.5
MOST_SETS = 3000  # of Macs that are compared
# So that it takes under a second.
MOST_STARTS, MOST_TRIED, MOST_CHANGES, BLOCKS = 4, 5, 40, 8
MOST_PARTS = 10  # of the model
TRIED_OUT = 4  # changes, the most promising ones
MOST_GROUPS = 48
TWICE = 2.0  # what a change costs has to be saved so many times


@dataclass(frozen=True)
class Mac:
    id: str
    room_gb: float
    speed: float  # tokens a second if it had the whole model
    link: float = math.inf  # bytes a second to other Macs, one way
    join_s: float = 0.0  # until it has loaded all layers. Less for some of them
    stays: float = 1.0  # the chance that it's still there an hour later
    helped: float = 0.0  # hours, lately
    loaded: Layers | None = None  # it can only have some of these
    has: Layers | None = None  # what it does already. None: it takes no part yet
    alone: float | None = None  # ``speed``, as measured while it had no others: larger groups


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
    steps: int = 1000  # that are left
    state_bytes: float = 0.0  # of all layers: what a Mac gets that takes them over
    writes: bool = False  # answers too, for which one Mac needs all layers
    # What the steps so far said about these estimates (``sharing.Trust``).
    slower: float = 1.0  # times as long as estimated, if several Macs work together
    sooner: float | None = None  # what a further Mac has to bring. None: ``SOONER``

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
    alone_s: float = math.inf  # on the one Mac that has it, or on as few as can hold it
    few: int = 1  # Macs that this is about
    why: str = ""  # why no more Macs, in words for the run's page

    @property
    def gain(self) -> float:
        return self.alone_s / self.seconds if self.holds else 0.0


Held = tuple[tuple[Mac, Layers], ...]


def plan(macs: list[Mac], work: Work, first: str | None = None) -> Plan:
    """``first``: the Mac that has the run already, with all layers. It takes part in any case."""
    able = [m for m in macs if _may(m, work.whole, work)]
    there: Held = tuple((m, m.has) for m in macs if m.has is not None)
    if able and (first is not None or not there):
        one = next((m for m in able if m.id == first), None) or min(
            able, key=lambda m: _until_over(((m, work.whole),), work, step_s)
        )
        base: Held = ((one, work.whole),)
        starts = [base, *_stages(one, macs, work)]
        if first is None:  # the fastest may have a slow connection
            starts += _stages(None, macs, work)
    elif there and _covers(there, work):
        base = _as_few(there, work)
        starts = [base, *_stages(None, macs, work)]
    else:
        found = _fewest(macs, work)
        if found is None:
            return Plan(why=_too_big(macs, work))
        base, starts = found, [found, *_stages(None, macs, work)]
    if there and _covers(there, work):
        starts.append(there)
    starts = _promising(starts, work)
    must = base[0][0].id if able and first is not None else None
    best = _best((_improved(held, macs, work, must) for held in [base, *starts]), work)
    alone = step_s(base, work)
    several = sum(m.has is not None for m, _ in best) > 1
    enough = STILL_WORTH_IT if several else WORTH_IT
    if len(base) == 1 and _until_over(base, work, step_s) < enough * _until_over(
        best, work, step_s
    ):
        why = _why_alone(macs, base[0][0], work, alone)
        return Plan({base[0][0].id: work.whole}, alone, alone, why=why)
    left = [m for m in macs if m not in [h for h, _ in best]]
    why = f"Another Mac wouldn't make it end {1 - _bar(work):.0%} sooner." if left else ""
    held = sorted(best, key=lambda h: (h[1], h[0].id != must))
    return Plan({m.id: layers for m, layers in held}, step_s(best, work), alone, len(base), why)


def until_over(macs: list[Mac], holds: dict[str, Layers], work: Work) -> float:
    """Seconds, for a plan that was made before."""
    return _until_over(tuple((m, holds[m.id]) for m in macs if m.id in holds), work, step_s)


# How long it takes


def step_s(held: Held, work: Work) -> float:
    """Tried out group by group, as the team would do it."""
    if len(held) == 1 and held[0][0].alone:
        return work.tokens / held[0][0].alone
    macs = [(Tried(m.speed * work.layers, m.link), layers) for m, layers in held]
    groups = min(work.groups, MOST_GROUPS)
    computing = step_takes(macs, work.layers, work.tokens, groups, work.across_bytes, LATENCY_S)
    return (computing + _rings_s(held, work)) * (work.slower if len(held) > 1 else 1.0)


def _at_best_s(held: Held, work: Work) -> float:
    """The same, but quick to say: if every Mac always had something to do."""
    if len(held) == 1:
        return step_s(held, work)
    each, way = work.tokens / work.groups, _once(held, work)
    once = sum((b - a) / work.layers / m.speed for m, (a, b) in way)
    rest = (work.tokens - each) / _pace(held, work)
    slower = work.slower if len(held) > 1 else 1.0
    return (rest + each * once + _rings_s(held, work)) * slower


def _until_over(held: Held, work: Work, step_s: Callable[[Held, Work], float]) -> float:
    """Seconds until the run ends: who joins, the steps, and what's lost if somebody leaves."""
    step = step_s(held, work)
    steps = work.steps * step
    needed = _only_one_has(held, work)
    lost = sum(
        _leaves_an_hour(m) * steps / 3600 * (NEW_TEAM_S if m.id in needed else step)
        for m, _ in held
    )
    return steps + lost + sum(_change_s(m, layers, work) for m, layers in held)


def _leaves_an_hour(mac: Mac) -> float:
    """How many times. It may come back, or another one that's like it."""
    return -math.log(max(mac.stays, 0.05))


def _only_one_has(held: Held, work: Work) -> dict[str, int]:
    """Macs without which it can't go on, and how many layers that's about."""
    found: dict[str, int] = {}
    for a, b in itertools.pairwise([0, *_edges(held), work.layers]):
        having = [m.id for m, (x, y) in held if x <= a and b <= y]
        if len(having) == 1:
            found[having[0]] = found.get(having[0], 0) + b - a
    return found


def _ring_s(macs: list[Mac], size: float) -> float:
    """Each Mac sends the next one nearly everything twice, all at the same time."""
    n = len(macs)
    if n < 2:
        return 0.0
    return 2 * (n - 1) * (size / n / min(m.link for m in macs) + LATENCY_S)


def _rings_s(held: Held, work: Work) -> float:
    """Layers that several Macs have: their gradients are added up. All rings go at the same time,
    but a Mac that's in several has one connection for all of them."""
    sent, waits = [0.0] * len(held), 0.0
    for a, b in itertools.pairwise([0, *_edges(held), work.layers]):
        ring = [i for i, (_, (x, y)) in enumerate(held) if x <= a and b <= y]
        if (n := len(ring)) < 2:
            continue
        for i in ring:
            sent[i] += 2 * (n - 1) / n * work.adapter_bytes * (b - a) / work.layers
        waits = max(waits, 2 * (n - 1) * LATENCY_S)
    # A ring goes as fast as the slowest one in it, and most are in one with it.
    slowest = min((m.link for (m, _), size in zip(held, sent, strict=True) if size), default=1.0)
    return max(sent, default=0.0) / slowest + waits


def _edges(held: Held) -> list[int]:
    return sorted({at for _, layers in held for at in layers})[1:-1]


def _once(held: Held, work: Work) -> list[tuple[Mac, Layers]]:
    """One way through all layers, with as few Macs as possible."""
    at, way = 0, []
    while at < work.layers:
        mac, layers = max((h for h in held if h[1][0] <= at < h[1][1]), key=lambda h: h[1][1])
        way.append((mac, (at, layers[1])))
        at = layers[1]
    return way


def _pace(held: Held, work: Work) -> float:
    """Tokens a second, if every Mac always has something to do: the layers from any one to any
    other can't go faster than all Macs that have some of them. A Mac with some of the layers is no
    faster than its connection brings it something."""
    marks = [0, *_edges(held), work.layers]
    at = {mark: i for i, mark in enumerate(marks)}
    ends, begins = [0.0] * (len(marks) + 1), [0.0] * (len(marks) + 1)
    for mac, (a, b) in held:
        crossing = work.across_bytes * ((a > 0) + (b < work.layers))
        rate = mac.speed * work.layers
        if crossing:
            rate = min(rate, mac.link / crossing * (b - a))
        ends[at[b]] += rate
        begins[at[a]] += rate
    # Those that end up to a mark, and those that begin at one or later, have nothing in between.
    before = list(itertools.accumulate(ends))
    after = list(itertools.accumulate(reversed(begins)))[::-1]
    everybody = after[0]
    return min(
        (everybody - before[i] - after[j]) / (marks[j] - marks[i])
        for i, j in itertools.combinations(range(len(marks)), 2)
    )


def _change_s(mac: Mac, layers: Layers, work: Work) -> float:
    """What it costs the run until this Mac has these layers as they are now."""
    a, b = layers
    kept = max(min(b, mac.has[1]) - max(a, mac.has[0]), 0) if mac.has is not None else 0
    if kept == b - a:
        return 0.0
    sent = work.state_bytes * (b - a - kept) / work.layers / mac.link
    joins = mac.join_s * (b - a) / work.layers if mac.has is None else 0.0
    return TWICE * (sent + joins)


# Who takes part


def _bar(work: Work) -> float:
    return SOONER if work.sooner is None else work.sooner


def _score(held: Held, work: Work, step_s: Callable[[Held, Work], float] = step_s) -> float:
    """Less is better: when it's over, and each further Mac has to be worth it. One that's there
    already has it easier, so that it doesn't come and go."""
    bar = math.prod(_bar(work) if m.has is None else STAYS for m, _ in held)
    return _until_over(held, work, step_s) / bar


def _best(ways: Iterable[Held], work: Work) -> Held:
    """If several are nearly the same: with fewer layers that depend on one Mac, and then with Macs
    that helped least lately."""
    scored = [(_score(held, work), held) for held in ways]
    lowest, best = min(scored, key=lambda w: w[0])
    limit, over = lowest * SAME, _until_over(best, work, step_s) * SAME
    scored = [w for w in scored if w[0] <= limit and _until_over(w[1], work, step_s) <= over]

    def order(way: tuple[float, Held]) -> tuple[int, float, float]:
        score, held = way
        alone = sum(_only_one_has(held, work).values()) if len(held) > 1 else 0
        return alone, sum(m.helped for m, _ in held if m.has is None), score

    return min(scored, key=order)[1]


def _improved(held: Held, macs: list[Mac], work: Work, must: str | None) -> Held:
    """One change after another, as long as it gets better by it."""
    now = _score(held, work)
    for _ in range(MOST_CHANGES):
        ways = [(_score(way, work, _at_best_s), way) for way in _changes(held, macs, work, must)]
        ways = [way for score, way in heapq.nsmallest(TRIED_OUT, ways, key=lambda w: w[0])]
        tried = [(_score(way, work), way) for way in ways]
        best = min(tried, key=lambda w: w[0], default=(math.inf, held))
        if best[0] >= now * STAYS:  # a small gain isn't worth a plan that's less simple
            break
        now, held = best
    return held


def _changes(held: Held, macs: list[Mac], work: Work, must: str | None) -> Iterator[Held]:
    def good(way: Held) -> bool:
        return _covers(way, work) and not (work.writes and all(h[1] != work.whole for h in way))

    for i, (mac, layers) in enumerate(held):
        others = (*held[:i], *held[i + 1 :])
        if mac.id != must and good(others):
            yield others
        for new in _choices(mac, work):
            way = (*held[:i], (mac, new), *held[i + 1 :])
            if new != layers and good(way):
                yield way
    for edge in _edges(held):  # where one ends and another begins, a layer earlier or later
        for to in (edge - 1, edge + 1):
            way = tuple((m, (to if a == edge else a, to if b == edge else b)) for m, (a, b) in held)
            if all(a < b and _may(m, (a, b), work) for m, (a, b) in way) and good(way):
                yield way
    there = [m for m, _ in held]
    left = [m for m in macs if m not in there]
    left.sort(key=lambda m: (-min(m.speed, m.link / max(work.across_bytes, 1.0)), m.helped))
    for mac in left[:MOST_TRIED]:
        for new in _choices(mac, work):
            yield (*held, (mac, new))
            less = tuple((m, _without(layers, new)) for m, layers in held if m.id != must)
            less = (*((m, layers) for m, layers in held if m.id == must), *less)
            if less != held and good(way := (*less, (mac, new))):
                yield way


def _without(layers: Layers, new: Layers) -> Layers:
    """What's left if somebody else takes over the new ones, at one end."""
    (a, b), (x, y) = layers, new
    if a < x < b <= y:
        return a, x
    if x <= a < y < b:
        return y, b
    return layers


def _promising(ways: Iterable[Held], work: Work) -> list[Held]:
    """For each number of Macs, two that look best are tried out."""
    looks: dict[int, dict[float, Held]] = {}
    for held in ways:  # equal Macs give the same way many times
        looks.setdefault(len(held), {})[round(_score(held, work, _at_best_s), 6)] = held
    best = [some[score] for some in looks.values() for score in heapq.nsmallest(3, some)]
    return heapq.nsmallest(MOST_STARTS, best, key=lambda held: _score(held, work))


def _stages(first: Mac | None, macs: list[Mac], work: Work) -> Iterator[Held]:
    """The model in some parts, and each part on some Macs. One part is sharing the batches, one Mac
    for each part is splitting the model. ``first``: takes part in any case. If it has all layers,
    also with that and the others in parts beside it."""
    others = [m for m in macs if m is not first]
    speeds = sorted({m.link for m in others}, reverse=True)
    beside = first is not None and _may(first, work.whole, work)
    # A slow connection holds everybody up, so some speeds are tried as the slowest.
    for slowest in speeds[:: max(len(speeds) // 4, 1)]:
        near = sorted((m for m in others if m.link >= slowest), key=lambda m: (-m.speed, m.helped))
        for count in range(1, len(near) + 1):
            some = near[:count]
            for parts in range(1, min(count, work.layers, MOST_PARTS) + 1):
                if beside and (held := _in_parts(some, parts, work)):
                    yield ((first, work.whole), *held)
            if work.writes:
                continue
            some = [first, *some] if first is not None else some
            for parts in range(1, min(len(some), work.layers, MOST_PARTS) + 1):
                if held := _in_parts(some, parts, work):
                    yield held


def _in_parts(macs: list[Mac], parts: int, work: Work) -> Held | None:
    """All parts take about as long as each other. Macs with little room are together, so that their
    part can be small."""
    teams: list[list[Mac]] = [[] for _ in range(parts)]
    if all(_may(m, (0, -(-work.layers // parts)), work) for m in macs):
        for mac in macs:  # the fastest first, to where the least is
            min(teams, key=lambda t: sum(m.speed for m in t)).append(mac)
    else:
        by_room = sorted(macs, key=lambda m: m.room_gb if m.loaded is None else math.inf)
        for i, mac in enumerate(by_room):
            teams[i * parts // len(macs)].append(mac)
    if any(m.loaded is not None for m in macs):  # where they have their layers
        teams.sort(key=lambda t: min((m.loaded or work.whole)[0] for m in t))
    speeds, most = [sum(m.speed for m in t) for t in teams], []
    for i, team in enumerate(teams):
        ends = work.words_gb if i in (0, parts - 1) else 0.0
        room = min(m.room_gb if m.loaded is None else math.inf for m in team)
        fit = (room - EXTRA_GB) / FACTOR - ends
        most.append(
            min(math.floor(fit / work.layer_gb + 1e-9), work.layers)
            if work.layer_gb and fit < math.inf
            else work.layers
        )
    if min(most) < 1 or sum(most) < work.layers:
        return None
    counts = [1] * parts
    for _ in range(work.layers - parts):
        i = min(
            (i for i in range(parts) if counts[i] < most[i]),
            key=lambda i: (counts[i] + 1) / speeds[i],
        )
        counts[i] += 1
    ends = list(itertools.accumulate(counts, initial=0))
    held = tuple((m, (ends[i], ends[i + 1])) for i, team in enumerate(teams) for m in team)
    return held if all(_may(m, layers, work) for m, layers in held) else None


def _covers(held: Held, work: Work) -> bool:
    at = 0
    for a, b in sorted(layers for _, layers in held):
        if a > at:
            return False
        at = max(at, b)
    return at == work.layers


def _as_few(there: Held, work: Work) -> Held:
    """As cover all layers."""
    way = [mac for mac, _ in _once(there, work)]
    return tuple(h for h in there if h[0] in way)


def _may(mac: Mac, layers: Layers, work: Work) -> bool:
    if mac.loaded is not None:
        return mac.loaded[0] <= layers[0] and layers[1] <= mac.loaded[1]
    return work.fits(mac, layers)


def _choices(mac: Mac, work: Work) -> list[Layers]:
    """Some that it could have. Others are found by moving where two Macs meet."""
    blocks = min(BLOCKS, work.layers)
    marks = {work.layers * i // blocks for i in range(blocks + 1)}
    if mac.loaded is not None:
        a, b = mac.loaded
        return list(itertools.combinations(sorted({a, b, *(m for m in marks if a < m < b)}), 2))
    some = [s for s in itertools.combinations(sorted(marks), 2) if work.fits(mac, s)]
    return list(dict.fromkeys([*some, *_that_fit(mac, work)]))


def _that_fit(mac: Mac, work: Work) -> list[Layers]:
    """The longest stretches it has room for, from each layer on."""
    found: list[Layers] = []
    for first in range(work.layers):
        last = next((b for b in range(work.layers, first, -1) if work.fits(mac, (first, b))), None)
        if last is not None and (not found or last > found[-1][1]):
            found.append((first, last))
    return found


# No Mac has room for all of it


def _fewest(macs: list[Mac], work: Work) -> Held | None:
    by_room = sorted(macs, key=lambda m: -m.room_gb)
    for count in range(2, len(macs) + 1):
        sets = itertools.islice(itertools.combinations(by_room, count), MOST_SETS)
        if found := [held for some in sets if (held := _divide(some, work))]:
            found = heapq.nsmallest(TRIED_OUT, found, key=lambda h: _at_best_s(h, work))
            return _best(found, work)
    return None


def _divide(macs: tuple[Mac, ...], work: Work) -> Held | None:
    """All layers, once. Each Mac gets as many as its speed deserves and its memory holds."""
    best = None
    for first, last in itertools.permutations(macs, 2):
        order = [first, *(m for m in macs if m not in (first, last)), last]
        counts = _counts(order, work)
        if counts is None:
            continue
        ends = list(itertools.accumulate(counts, initial=0))
        held = tuple((m, (ends[i], ends[i + 1])) for i, m in enumerate(order))
        if best is None or _at_best_s(held, work) < _at_best_s(best, work):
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


# In words


def _too_big(macs: list[Mac], work: Work) -> str:
    room = sum(max(m.room_gb - EXTRA_GB, 0) / FACTOR for m in macs)
    need = work.gb(work.whole)
    return f"It needs {need:.0f} GB, and all Macs together have room for {room:.0f} GB."


def _why_alone(macs: list[Mac], first: Mac, work: Work, alone: float) -> str:
    others = [m for m in macs if m is not first]
    if not others:
        return ""
    if work.groups < 2:
        return "Each step is too small to be shared."
    passing = min(_ring_s([first, m], work.adapter_bytes) for m in others)
    if passing > alone / 2:
        return (
            f"A second Mac wouldn't help: a step takes {_said(alone)}, and passing the results on "
            f"would take {_said(passing)}. With bigger batches it would."
        )
    if min(m.join_s for m in others) > work.steps * alone / 4:
        return "The run is over before another Mac would be of use."
    return "A second Mac would make too little difference."


def _said(seconds: float) -> str:
    return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"
