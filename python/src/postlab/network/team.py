"""The Macs that train one run together (SPEC-shared-batches, SPEC-split-model). Often it's one.

Which layers each has comes from ``plan.py``. The team hands out the groups of a batch, has the Macs
add up their gradients, and has all of them take the same step. If a Mac leaves and the others have
all layers, they do its work again. If not, the error goes to the run, which goes on from its copy
with another team.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import math
import shutil
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from postlab import _types as types
from postlab import progress
from postlab._client import APIError
from postlab.network import state_files
from postlab.network.batches import Batch, groups
from postlab.network.place import LOST, Place, adapter_of
from postlab.network.plan import LATENCY_S
from postlab.network.ways import FORWARD, Way, stretches_of, that_start

SCALES = (1.0, 2.0**-6, 2.0**-12)  # the engine's, for numbers too large for 16 bits
OTHERS_CAN_S = 20.0  # how long a Mac may be silent if the others have its layers too
GROUPS_EACH = 3  # at least so many for each Mac, if there are enough examples
AGAIN = 1.25  # a Mac that had nothing to do in a step is taken to be so much faster
NEWEST = 0.3  # how much the newest group counts in what's known about a Mac's speed
STATES_ON = 2  # Macs that keep a saved state until it's here
ROOM = 512  # tokens at once, for a Mac that doesn't say
CANT_WRITE = "A model that's split over several Macs can't write text yet. Held-out checks work."
NOT_FINITE = "The training's numbers got too large to compute with. Try a lower learning rate."


@dataclass(eq=False)
class Hand:
    """One Mac of the team."""

    place: Place
    layers: types.Layers | None = None  # that it trains. None: all of them
    loaded: types.Layers | None = None  # it can only train some of these. None: all
    session_id: str = ""
    room: int = ROOM  # tokens at once
    speed: float | None = None  # layers x tokens a second
    alone: float | None = None  # tokens a second, in the last step without others
    link: float | None = None  # bytes a second to the next Mac
    under_way: int = 0  # groups
    free_at: float = 0.0  # when it will have done them, as far as we know
    did: float = 0.0  # layers x tokens in this step
    trained: float = 0.0  # its ``place.trained`` when the step began
    lost: APIError | None = None
    reached: set[str] = field(default_factory=set)  # Macs to which its way is measured

    def __post_init__(self) -> None:
        self.loaded = self.loaded or self.layers

    @property
    def id(self) -> str:
        return self.place.id

    @property
    def me(self) -> types.Member:
        return self.place.member(self.session_id)

    def has(self, layers: types.Layers) -> bool:
        return self.layers is None or (self.layers[0] <= layers[0] and layers[1] <= self.layers[1])

    def could(self, layers: types.Layers) -> bool:
        """Has loaded them, whether it trains them or not."""
        return self.loaded is None or (self.loaded[0] <= layers[0] and layers[1] <= self.loaded[1])

    def began(self, made: types.CreateSessionResponse) -> None:
        self.session_id = made.session_id
        self.room = made.model_info.get("tokens_at_once", ROOM)


@dataclass(eq=False)
class Piece:
    """A group of a batch."""

    ask: types.ForwardBackwardRequest
    group: list[int] | None  # its places in the batch. None: only its gradients are missing
    forward_only: bool = False
    way: Way[Hand] = ()

    @property
    def tokens(self) -> int:
        lengths = [d.model_input.length for d in self.ask.data]
        return len(lengths) * max(lengths)

    @property
    def work(self) -> float:
        """Tokens that would be as much to do, if they went forward and back."""
        return self.tokens * (FORWARD if self.forward_only else 1)

    def halves(self) -> list[Piece]:
        half = len(self.ask.data) // 2
        return [
            Piece(
                self.ask.model_copy(update={"data": self.ask.data[some]}),
                None if self.group is None else self.group[some],
                self.forward_only,
            )
            for some in (slice(None, half), slice(half, None))
        ]


@dataclass
class Took:
    """What a step was, and where its time went, in seconds."""

    examples: int = 0
    tokens: int = 0  # as ``Piece.work``
    computing: float = 0.0
    adding_up: float = 0.0
    macs: list[Did] = field(default_factory=list)


@dataclass
class Did:
    """What one Mac did of a step."""

    hand: Hand
    work: float  # layers x tokens
    seconds: float | None  # that it computed


def is_team(mac: str) -> bool:
    """Where a saved state is: in parts, which only that team can put together."""
    return mac.startswith("team-")


class HandLost(APIError):
    def __init__(self, hand: Hand, why: APIError):
        super().__init__(why.status, why.code, why.message)
        self.hand, self.why = hand, why


class Team:
    _ids = itertools.count(1)

    def __init__(self, hands: list[Hand], gone: Callable[[Hand], None] = lambda _: None):
        """``gone``: is told of a Mac that the others went on without."""
        self.hands, self.gone = hands, gone
        self.id = f"team-{next(self._ids)}-{hands[0].id}"  # who has a state that's in parts
        self.count = 1  # layers of the model, once a Mac has said it
        self.adapter_bytes = 0
        self.across_bytes = 0.0  # for each token, from one layer to the next
        self.took = Took()  # so far in this step
        self.last = Took()  # the whole step before
        self.worked: float | None = None  # seconds. None: a Mac's PostLab is too old to say
        self._seen: dict[Hand, float] = {}
        self._names = itertools.count(1)
        self._since: list[Piece] = []  # whose gradients the next step takes
        self._owed: list[Piece] | None = None  # the same, if the Macs don't have them now
        self._patience_s: float | None = None
        self.stepped = False  # from then on Adam has a memory
        self._guests: list[Hand] = []  # may join soon
        self._meeting = asyncio.Lock()

    @property
    def parted(self) -> bool:
        """At least one of them has only some of the layers."""
        return any(h.layers not in (None, (0, self.count)) for h in self.hands)

    @property
    def split(self) -> bool:
        """No Mac has all layers."""
        return not self.whole

    @property
    def whole(self) -> list[Hand]:
        """The Macs with all layers. The first one also writes the run's answers."""
        return [h for h in self.hands if h.has((0, self.count)) and h.lost is None]

    @property
    def writers(self) -> list[Hand]:
        """The Macs that have loaded the whole model, whatever they train of it."""
        return [h for h in self.hands if h.could((0, self.count)) and h.lost is None]

    @property
    def name(self) -> str:
        return self.hands[0].place.name

    @property
    def to_blame(self) -> list[str]:
        return [h.id for h in self.hands if h.lost is not None]

    def be_patient(self, seconds: float) -> None:
        """How long a Mac may be silent. The others only wait for one that they need."""
        self._patience_s = seconds
        for hand in self.hands:
            dear = not self.cover([h for h in self.hands if h is not hand])
            hand.place.patience_s = seconds if dear else min(seconds, OTHERS_CAN_S)

    def _count_work(self) -> None:
        """They compute at the same time, so it's the one that had the most to do."""
        now = {h: h.place.worked for h in self.hands if h.place.worked is not None}
        if now:
            more = max(worked - self._seen.get(h, 0.0) for h, worked in now.items())
            self.worked = (self.worked or 0.0) + max(more, 0.0)
        elif self.hands:
            self.worked = None
        self._seen = now

    # Its beginning and its end

    async def create(self, req: types.CreateSessionRequest) -> None:
        async def one(hand: Hand) -> types.CreateSessionResponse:
            hand.loaded = hand.layers
            return await hand.place.create(req.model_copy(update={"layers": hand.layers}))

        await self._begin(one)

    async def from_state(self, paths: dict[str, str], with_optimizer: bool) -> None:
        """``paths``: by the Macs' IDs. They have only the layers that a Mac needs."""

        async def one(hand: Hand) -> types.CreateSessionResponse:
            hand.loaded = hand.layers
            return await hand.place.from_state(paths[hand.id], with_optimizer, hand.layers)

        await self._begin(one)

    async def _begin(self, one: Callable[[Hand], Awaitable[types.CreateSessionResponse]]) -> None:
        made = await self._each(one)
        for hand, one_made in zip(self.hands, made, strict=True):
            hand.began(one_made)
        await self._introduce(self.hands)
        self.knows(made)
        self._count_work()

    async def _introduce(self, new: list[Hand]) -> None:
        """All hear of each other, and the new ones look for a direct way to everybody else."""
        if len(self.hands) < 2:
            return
        async with self._meeting:
            await self._each(self._tell)
            known = [h for h in self.hands if h not in new]
            to = {h: [*known, *new[:i]] for i, h in enumerate(new)}
            await self._each(lambda h: self._look(h, to[h]), new)

    async def _tell(self, hand: Hand) -> None:
        """Whose work it may take."""
        macs = [h.id for h in [*self.hands, *self._guests] if h is not hand]
        await hand.place.works_with(hand.session_id, list(dict.fromkeys(macs)))

    async def _look(self, hand: Hand, to: list[Hand]) -> None:
        """For a direct way to them, and how fast it is."""
        to = [h for h in to if h.id not in hand.reached]
        if not to:
            return
        rates = await hand.place.reach(hand.session_id, [h.me for h in to])
        if None in rates:
            other = to[rates.index(None)].place.name
            why = f"{hand.place.name} and {other} can't reach each other directly."
            raise HandLost(hand, APIError(409, "no_way", why))
        hand.link = min([hand.link or math.inf, *rates])
        hand.reached |= {h.id for h in to}

    async def meet(self, hand: Hand) -> None:
        """While the run goes on: how fast its way to the others is. Then it's known whether it
        should take part."""
        async with self._meeting:
            self._guests.append(hand)
            others = [h for h in [*self.hands, *self._guests] if h is not hand]
            try:
                await asyncio.gather(*(self._tell(h) for h in [*others, hand]))
                await self._look(hand, others)
            except BaseException:
                self._guests.remove(hand)
                raise

    def not_coming(self, hand: Hand) -> None:
        self._guests = [h for h in self._guests if h is not hand]

    def knows(self, made: list[types.CreateSessionResponse]) -> None:
        info = made[0].model_info
        self.count = info.get("of_layers", 1)
        parts = {tuple(m.model_info.get("layers", (0, 1))): m.model_info for m in made}
        self.adapter_bytes = 4 * sum(i.get("trainable_params", 0) for i in parts.values())

    async def send_state(self, folder: Path) -> dict[str, str]:
        """To each Mac, what it needs of it. Returns the paths there."""
        cut = folder.with_name(f"{folder.name}.for-{self.id}")
        shutil.rmtree(cut, ignore_errors=True)
        count = await asyncio.to_thread(state_files.layers_in, folder) if self.parted else 0

        async def one(hand: Hand) -> str:
            if hand.layers is None:
                return await hand.place.send_state(folder)
            part = cut / str(self.hands.index(hand))
            await asyncio.to_thread(state_files.take, folder, hand.layers, count, part)
            return await hand.place.send_state(part)

        try:
            paths = await self._each(one)
        finally:
            shutil.rmtree(cut, ignore_errors=True)
        return dict(zip([h.id for h in self.hands], paths, strict=True))

    async def forget(self, paths: dict[str, str]) -> None:
        await asyncio.gather(*(h.place.forget(paths[h.id]) for h in self.hands if h.id in paths))

    async def end(self) -> None:
        ends = [h.place.end(h.session_id) for h in self.hands if h.session_id]
        await asyncio.gather(*ends, return_exceptions=True)

    async def close(self) -> None:
        for hand in self.hands:
            await hand.place.close()

    # A batch

    async def batch(
        self, ask: types.ForwardBackwardRequest, forward_only: bool
    ) -> types.ForwardBackwardOutput:
        """Each group goes its own way through the layers. Whoever is free takes the next."""
        batch, began, before = Batch(ask), time.monotonic(), None
        try:
            await self._whole_again()
            before = list(self._since)
            cut = groups(batch.lengths, self._at_once(batch))
            await self._do([Piece(batch.part(g), g, forward_only) for g in cut], batch)
        except APIError as e:
            # None of this batch counts then. What came before it still does.
            if before is not None and e.code not in LOST:
                self._since, self._owed = [], before
            raise
        finally:
            self._count_work()
        if not forward_only:
            self.took.examples += len(batch.lengths)
        self.took.tokens += round(sum(batch.lengths) * (FORWARD if forward_only else 1))
        self.took.computing += time.monotonic() - began
        return batch.whole()

    def _at_once(self, batch: Batch) -> int:
        """Tokens in a group: few enough that all Macs have something to do until the end."""
        room, total = min(h.room for h in self.hands), sum(batch.lengths)
        if len(self.hands) > 1:
            room = min(room, total // (GROUPS_EACH * len(self.hands)))
        return max(room, max(batch.lengths))

    async def _do(self, todo: list[Piece], batch: Batch | None = None) -> None:
        todo.sort(key=lambda piece: -piece.tokens)
        running: dict[asyncio.Task, Piece] = {}

        async def stop() -> list[Piece]:
            await _stopped(running)
            stopped = list(running.values())
            for piece in stopped:
                self._ends(piece)
            running.clear()
            return stopped

        try:
            while todo or running:
                for piece in self._that_start(todo):
                    self._starts(piece)
                    running[asyncio.create_task(self._group(piece))] = piece
                done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if task not in running:
                        continue  # called off with the others
                    piece = running.pop(task)
                    self._ends(piece)
                    try:
                        out = task.result()
                    except HandLost as e:
                        todo.append(piece)
                        if self._shares(e.hand, [piece, *running.values(), *self._since]):
                            # What others did for the same groups is of no use without its part.
                            todo += [*await stop(), *self._again(self._since)]
                            self._lose(e)
                            await self._start_over()
                        else:
                            alone = [p for p in self._since if p.way[0][0] is e.hand]
                            self._since = [p for p in self._since if p not in alone]
                            todo += self._again(alone)
                            self._lose(e)
                    except APIError as e:
                        if e.code != "gpu_failed" or len(piece.ask.data) == 1:
                            raise
                        for hand, _ in piece.way:
                            hand.room = min(hand.room, max(piece.tokens // 2, 1))
                        todo += piece.halves()
                        if len(piece.way) > 1:
                            todo += [*await stop(), *self._again(self._since)]
                            await self._start_over()
                    else:
                        if batch is not None and piece.group is not None:
                            batch.got(piece.group, out)
                        if not piece.forward_only:
                            self._since.append(piece)
        finally:
            await stop()

    @staticmethod
    def _again(pieces: list[Piece]) -> list[Piece]:
        return [Piece(p.ask, None) for p in pieces]

    @staticmethod
    def _shares(hand: Hand, pieces: list[Piece]) -> bool:
        return any(len(p.way) > 1 and any(h is hand for h, _ in p.way) for p in pieces)

    async def _group(self, piece: Piece) -> types.ForwardBackwardOutput:
        began, way, hands = time.monotonic(), piece.way, [h for h, _ in piece.way]
        for scale in SCALES:
            name = f"g{next(self._names)}"
            parts = [
                types.PartRequest(
                    group=name,
                    layers=layers,
                    data=piece.ask.data,
                    loss_fn=piece.ask.loss_fn,
                    loss_fn_config=piece.ask.loss_fn_config,
                    scale=scale,
                    forward_only=piece.forward_only,
                    before=hands[i - 1].me if i else None,
                    after=hands[i + 1].me if i + 1 < len(way) else None,
                )
                for i, (_, layers) in enumerate(way)
            ]
            asks = dict(zip(hands, parts, strict=True))
            said = await self._each(lambda h, a=asks: h.place.part(h.session_id, a[h]), hands)
            good = all(s.good for s in said)
            if len(way) > 1 and not piece.forward_only:
                counts = {name: good}
                await self._each(lambda h, c=counts: h.place.settle(h.session_id, c), hands)
            if good:
                if not self.parted and scale == 1.0 and not piece.forward_only:
                    self._saw(hands[0], self.count * piece.tokens, time.monotonic() - began)
                return said[-1].output
        raise APIError(422, "not_finite", NOT_FINITE)

    async def _each(
        self, ask: Callable[[Hand], Coroutine[Any, Any, Any]], hands: Iterable[Hand] | None = None
    ) -> list[Any]:
        """All at once. The first error is raised, and the others aren't waited for."""
        hands = list(self.hands if hands is None else hands)

        async def one(hand: Hand) -> Any:
            try:
                return await ask(hand)
            except HandLost:
                raise
            except APIError as e:
                if e.code in LOST:
                    lost = await self._cut_off(hand) if e.code == "no_way" else hand
                    raise HandLost(lost, e) from e
                raise

        tasks = [asyncio.create_task(one(hand)) for hand in hands]
        try:
            return await asyncio.gather(*tasks)
        except APIError as e:
            if e.code == "not_taken":  # by a Mac whose own answer says why
                await asyncio.wait(tasks, timeout=OTHERS_CAN_S)
                for task in tasks:
                    if task.done() and isinstance(task.exception(), HandLost):
                        raise task.exception() from None
            raise
        finally:
            await _stopped(tasks)

    async def _cut_off(self, hand: Hand) -> Hand:
        """It says that it can't reach another one, though both are there. The one to go on without:
        not the first, unless it's the one that reaches nobody."""
        first, others = self.hands[0], [h for h in self.hands if h is not hand]
        try:
            rates = await hand.place.reach(hand.session_id, [h.me for h in others])
        except APIError:
            return hand
        lost = [h for h, rate in zip(others, rates, strict=True) if rate is None]
        if len(lost) > 1 or (hand is not first and lost in ([], [first])):
            return hand
        return (lost or others)[-1]

    # Who does what

    def _stretches(self) -> list[tuple[types.Layers, list[Hand]]]:
        """Layers in a row that the same Macs have."""
        whole = (0, self.count)
        return stretches_of([(h, h.layers or whole) for h in self.hands], self.count)

    def cover(self, hands: list[Hand]) -> bool:
        return all(any(h.has((i, i + 1)) for h in hands) for i in range(self.count))

    def cover_more(self, hands: list[Hand], one: Hand) -> int:
        """Layers that only this one would bring."""
        ones = [(i, i + 1) for i in range(self.count)]
        return sum(one.has(layer) and not any(h.has(layer) for h in hands) for layer in ones)

    def usual(self) -> float:
        """Layers x tokens a second, for a Mac that nobody knows yet. Rather too few: then the
        first groups go to different Macs, and all are known after one step."""
        known = [h.speed for h in self.hands if h.speed]
        return sum(known) / len(known) if known else 100.0 * self.count

    def _that_start(self, todo: list[Piece]) -> list[Piece]:
        """Takes those out that start now, and says which way they go."""

        def cross_s(a: Hand, b: Hand, tokens: float) -> float:
            links = [h.link for h in (a, b) if h.link]
            return tokens * self.across_bytes / min(links, default=math.inf) + LATENCY_S

        stretches, now = self._stretches(), time.monotonic()
        most = len(stretches) + 1 if self.parted else 1
        for hand in self.hands:
            if hand.under_way and hand.free_at < now:
                # It's late, so nobody waits for it: it may well be as late again.
                hand.free_at = now + (now - hand.free_at)
        sizes = [piece.work for piece in todo]
        ways = dict(that_start(stretches, now, sizes, self.usual(), most, cross_s))
        starting = [todo[i] for i in ways]
        for piece, way in zip(starting, ways.values(), strict=True):
            piece.way = way
        todo[:] = [piece for i, piece in enumerate(todo) if i not in ways]
        return starting

    def _starts(self, piece: Piece) -> None:
        for hand, (a, b) in piece.way:
            work = piece.work * (b - a)
            hand.under_way += 1
            hand.did += work
            free = max(hand.free_at, time.monotonic())
            hand.free_at = free + work / (hand.speed or self.usual())

    def _ends(self, piece: Piece) -> None:
        for hand, _ in piece.way:
            hand.under_way -= 1
            if hand.under_way == 0:
                hand.free_at = 0.0

    def _saw(self, hand: Hand, work: float, seconds: float) -> None:
        now = work / max(seconds, 1e-3)
        hand.speed = now if hand.speed is None else hand.speed + NEWEST * (now - hand.speed)

    # The step

    async def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        try:
            await self._whole_again()
            began, norm = time.monotonic(), None
            while len(self.hands) > 1:
                since, self._since, self._owed = self._since, [], self._since
                try:
                    norm = await self._add_up()
                    self._since = since
                    break
                except HandLost as e:  # some may have the sum already, with its part in it
                    self._lose(e)
                    await self._whole_again()
            self.took.adding_up += time.monotonic() - began
            out = await self._step(params, norm)
        finally:
            self._count_work()
        self._since, self._owed = [], None
        if len(self.hands) == 1 and self.took.computing:
            self.hands[0].alone = self.took.tokens / self.took.computing
        for hand in self.hands:
            worked = hand.place.trained - hand.trained
            known = hand.place.worked is not None
            self.took.macs.append(Did(hand, hand.did, worked if known else None))
            if self.parted and hand.did and worked > 0:
                hand.speed = hand.did / worked
            elif hand.speed and not hand.did:  # maybe it was only slow at first: it gets a try
                hand.speed *= AGAIN
            hand.did, hand.trained = 0.0, hand.place.trained
        self.last, self.took, self.stepped = self.took, Took(), True
        return out

    async def _step(self, params: types.AdamParams, norm: float | None) -> types.OptimStepResponse:
        shared = [(layers, hands) for layers, hands in self._stretches() if len(hands) > 1]
        said: dict[Hand, types.OptimStepResponse] = {}
        prints: dict[Hand, dict[types.Layers, str]] = {}
        failed: dict[Hand, APIError] = {}

        async def step(hand: Hand) -> None:
            mine = [layers for layers, hands in shared if hand in hands]
            req = types.OptimStepRequest(
                adam_params=params, grad_norm=norm, fingerprints_of=mine or None
            )
            try:
                out = said[hand] = await hand.place.optim(hand.session_id, req)
                prints[hand] = dict(zip(mine, out.fingerprints or [], strict=True))
            except APIError as e:
                failed[hand] = e

        await asyncio.gather(*(step(hand) for hand in self.hands))
        for hand, e in failed.items():
            if not said and e.code not in LOST:
                raise e  # none of them took the step
            # It didn't take a step that others took, so it's out, whatever it says.
            self._lose(HandLost(hand, APIError(503, "unavailable", e.message)))
        self._since, self._owed = [], None
        for layers, hands in shared:
            hands = [h for h in hands if h in said]
            if wrong := [h for h in hands if prints[h][layers] != prints[hands[0]][layers]]:
                await self._same(layers, hands, wrong)
        if norm is None or params.grad_clip_norm <= 0:
            return next(iter(said.values())).model_copy(update={"fingerprints": None})
        return types.OptimStepResponse(metrics={"grad_norm": norm})

    async def _add_up(self) -> float:
        """Every Mac gets the gradients of the whole batch, for its layers. Returns how long all of
        them together are."""
        name, stretches = f"s{next(self._names)}", self._stretches()

        async def one(hand: Hand) -> float:
            mine = [(layers, hands) for layers, hands in stretches if hand in hands]
            rings = [
                types.Ring(layers=layers, members=[h.me for h in hands], place=hands.index(hand))
                for layers, hands in mine
            ]
            ask = types.AddUpRequest(name=name, rings=rings)
            said = await hand.place.add_up(hand.session_id, ask)
            hand.link = said.bytes_per_s or hand.link
            first = [hands[0] is hand for _, hands in mine]  # each ring counts once
            return sum(s for s, counts in zip(said.squares, first, strict=True) if counts)

        return math.sqrt(sum(await self._each(one)))

    async def _same(self, layers: types.Layers, hands: list[Hand], wrong: list[Hand]) -> None:
        """Chips may round differently. Then all go on with the first Mac's numbers."""
        while wrong:
            try:
                await self._copy(layers, hands[0], wrong)
                return
            except HandLost as e:
                if e.hand in self.hands:  # the others can't go on without it
                    raise
            hands = [h for h in hands if h in self.hands]
            wrong = hands[1:]

    async def _copy(self, layers: types.Layers, sender: Hand, to: list[Hand]) -> None:
        """One that leaves meanwhile would have the wrong numbers, so it's out."""
        to = list(to)
        while to:
            ask = types.CopyRequest(name=f"c{next(self._names)}", layers=layers)
            asks = {hand: ask.model_copy(update={"sender": sender.me}) for hand in to}
            asks[sender] = ask.model_copy(update={"to": [h.me for h in to]})
            try:
                await self._each(lambda h, a=asks: h.place.copy(h.session_id, a[h]), asks)
                return
            except HandLost as e:
                self._lose(e)
                if e.hand is sender:
                    raise
                to.remove(e.hand)
                # The sender still tries to reach it.
                await self._each(lambda h: h.place.start_over(h.session_id), [sender, *to])

    # Macs that leave and join

    def _lose(self, e: HandLost) -> None:
        """Raises it if the others can't go on without that Mac."""
        hand = e.hand
        if hand not in self.hands:
            return
        hand.lost = hand.lost or e.why
        others = [h for h in self.hands if h is not hand]
        if not self.cover(others):
            raise e
        self.hands = others
        if self._patience_s is not None:
            self.be_patient(self._patience_s)
        self.gone(hand)

    async def let_go(self, hand: Hand, why: str = "let_go") -> None:
        """Between two steps."""
        if not self._since and self._owed is None:
            with contextlib.suppress(HandLost):
                self._lose(HandLost(hand, APIError(409, why, "It isn't needed here any more.")))

    async def admit(self, hands: list[Hand]) -> None:
        """Between two steps, Macs that have loaded their layers. They get the weights as they are
        now, and count from the next step on."""
        await self.arrange(hands, {})

    async def arrange(self, new: list[Hand], holds: dict[str, types.Layers]) -> None:
        """Between two steps: some join, and others get different layers of those that they have
        loaded. ``holds``: what's different, by the Macs' IDs. Whoever has none yet gets them as
        they are now, from one that does."""
        if self._since or self._owed is not None:
            return
        old, all_new, whole = list(self.hands), new, (0, self.count)
        had = {h: h.layers or whole for h in old}
        for hand in new:
            hand.trained = hand.place.trained
            self.not_coming(hand)
        gets = {h: holds.get(h.id, h.layers or whole) for h in [*old, *new]}
        self.hands = [*old, *new]
        try:
            await self._start_over()  # they may have trained before
            await self._reachable(new)
            ways = stretches_of([*had.items(), *gets.items()], self.count)
            for (a, b), _ in ways:
                has, need = (
                    [h for h, (x, y) in some.items() if x <= a and b <= y and h in self.hands]
                    for some in (had, gets)
                )
                if need := [h for h in need if h not in has]:
                    await self._copy((a, b), has[0], need)
        except HandLost as e:
            # Who had the weights is gone, and nobody knows what the new ones have by now.
            for hand in [h for h in self.hands if h in all_new]:
                self.hands.remove(hand)
                self.gone(hand)
            if not self.cover(self.hands):
                self.hands = [h for h in old if h in self.hands or h is e.hand]
                raise
            gets = {}
        self._now_train({h: layers for h, layers in gets.items() if h in self.hands})
        if self._patience_s is not None:
            self.be_patient(self._patience_s)

    def _now_train(self, layers: dict[Hand, types.Layers]) -> None:
        before = {h: h.layers for h in layers}
        for hand, its in layers.items():
            hand.layers = None if its == (0, self.count) else its
        if not self.cover(self.hands):  # one that was to have some of them left meanwhile
            for hand, its in before.items():
                hand.layers = its

    async def make_whole(self) -> None:
        """So that one has all layers as they are now: to write with them."""
        if not self.whole and self.writers:
            await self._whole_again()
            await self.arrange([], {self.writers[0].id: (0, self.count)})

    async def _reachable(self, new: list[Hand]) -> list[Hand]:
        """Those of them that can stay."""
        while new := [h for h in new if h in self.hands]:
            try:
                await self._introduce(new)
                break
            except HandLost as e:
                self._lose(e)
        return new

    async def _start_over(self) -> None:
        """Nothing counts any more that was done since the last step."""
        self._since = []
        while True:
            try:
                await self._each(lambda h: h.place.start_over(h.session_id))
                return
            except HandLost as e:
                self._lose(e)

    async def _whole_again(self) -> None:
        """First what was left undone: Macs that left while nothing was asked of them, and work
        that has to be done again."""
        for hand in [h for h in self.hands if h.lost is not None]:
            self._owed = self._owed if self._owed is not None else self._since
            self._lose(HandLost(hand, hand.lost))
        if self._owed is None:
            return
        owed, self._since = self._owed, []
        self._owed = owed
        await self._start_over()
        await self._do(self._again(owed))
        self._owed = None

    # States. Where one is, is said by the Macs' IDs. One in parts is under the team's own ID.

    async def save(self, kind: str, name: str) -> dict[str, str]:
        """Weights to write with go on every Mac that can write."""
        if kind == "sampler_weights":
            await self.make_whole()
        while True:
            whole = self.whole
            few = whole if kind == "sampler_weights" else whole[:STATES_ON]
            hands = few or self.hands
            try:
                await self._whole_again()
                paths = await self._each(lambda h: h.place.save(h.session_id, kind, name), hands)
            except HandLost as e:
                self._lose(e)
                continue
            on = {h.id: path for h, path in zip(hands, paths, strict=True)}
            if whole:
                return on
            parts = {h.id: (on[h.id], *h.layers) for h in hands}  # they may have others later
            return {self.id: json.dumps(parts)}

    def has(self, on: dict[str, str]) -> bool:
        return self.id in on or any(h.id in on for h in self.hands)

    def drop(self, on: dict[str, str]) -> None:
        """It isn't there after all."""
        for one in (self.id, *(h.id for h in self.hands)):
            on.pop(one, None)

    async def forget_state(self, on: dict[str, str]) -> None:
        """It was deleted. A Mac that can't be reached deletes it after a day."""
        if self.id in on:
            on = {**on, **{mac: path for mac, (path, *_) in json.loads(on[self.id]).items()}}
        for hand in self.hands:
            if hand.id in on:
                await hand.place.forget_state(on[hand.id])

    async def fetch_state(self, on: dict[str, str], folder: Path) -> None:
        for hand in self.hands:
            if hand.id in on:
                return await hand.place.fetch_state(on[hand.id], folder)
        saved, parts, at = json.loads(on[self.id]), [], 0
        there = {h.id: h for h in self.hands}
        if gone := saved.keys() - there.keys():
            raise APIError(404, "checkpoint_not_found", f"{len(gone)} of its Macs left the run.")
        coming = folder.with_name(folder.name + ".parts")
        shutil.rmtree(coming, ignore_errors=True)
        try:
            for mac, (path, _, end) in sorted(saved.items(), key=lambda s: s[1][1:]):
                if end > at:
                    part = coming / str(at)
                    await there[mac].place.fetch_state(path, part)
                    parts.append((part, (at, end)))
                    at = end
            whole = coming / "whole"
            await asyncio.to_thread(state_files.put_together, parts, self.count, whole)
            shutil.rmtree(folder, ignore_errors=True)
            whole.rename(folder)
        finally:
            shutil.rmtree(coming, ignore_errors=True)

    async def bring(
        self, on: dict[str, str], folder: Path, add: Callable[[Any], None]
    ) -> progress.Adapter:
        for hand in self.hands:
            if hand.id in on:
                return await hand.place.bring(on[hand.id], folder, add)
        state = folder / "adapter-state"
        try:
            await self.fetch_state(on, state)
            return await asyncio.to_thread(adapter_of, state, folder)
        finally:
            shutil.rmtree(state, ignore_errors=True)


async def _stopped(tasks: Iterable[asyncio.Task]) -> None:
    tasks = list(tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
