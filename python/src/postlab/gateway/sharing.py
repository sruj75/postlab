"""Which Macs train a run together. For a model that one can hold it's worked out after every step,
from how fast they really were (SPEC-shared-batches). For one that's too big, before the run begins:
the Macs are timed, and get as many layers as they deserve (SPEC-split-model)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from postlab import models
from postlab._client import APIError
from postlab.gateway.place import Place
from postlab.gateway.plan import Mac, Plan, Work, plan, shared
from postlab.gateway.team import GROUPS_EACH, Hand, Team

LINK = 10e6  # bytes a second, until something big was sent
STRIKES = 3  # steps in a row that would have been faster without a Mac: then it's let go
NOT_AGAIN_S = 10 * 60.0


TIMED_WIDTH = 2048  # of the layer that the engine times: so many numbers in, and out
A_STEP = 4096, 8  # tokens and groups, before anything is known about the script


class Sharing:
    def __init__(self) -> None:
        self.plan: Plan | None = None  # the newest, of Macs that are there
        self._strikes: dict[Hand, int] = {}
        self._not_until: dict[str, float] = {}  # by ID: Macs that made it slower

    def no_use(self) -> set[str]:
        now = time.monotonic()
        return {mac for mac, until in self._not_until.items() if until > now}

    def with_these(self, team: Team, more: list[Hand], unknown: int = 0) -> Plan | None:
        """``unknown``: Macs that aren't there yet, taken to be as fast as the first one."""
        step, first = team.last, team.hands[0]
        if not team.whole or not step.examples or not first.speed:
            return None
        macs = [
            Mac(h.id, 0.0, (h.speed or first.speed) / team.count, h.link or LINK)
            for h in [*team.hands, *more]
        ]
        macs += [Mac(f"unknown-{i}", 0.0, macs[0].speed, LINK) for i in range(unknown)]
        work = Work(
            layers=team.count,
            layer_gb=0.0,
            words_gb=0.0,
            tied=False,
            adapter_bytes=team.adapter_bytes,
            across_bytes=0.0,
            tokens=step.tokens,
            groups=min(step.examples, GROUPS_EACH * len(macs)),
        )
        return shared(macs, work, first.id)

    def wants_another(self, team: Team, coming: int) -> bool:
        best = self.with_these(team, [], coming + 1)
        return best is not None and len(best.holds) > len(team.hands) + coming

    async def between_steps(self, team: Team, ready: list[Hand]) -> None:
        """``ready``: Macs that have the model, and could take part."""
        ready = [hand for hand in ready if hand.id not in self.no_use()]
        self.plan = best = self.with_these(team, ready)
        if best is None:
            return
        for hand in team.hands[1:]:
            strikes = 0 if hand.id in best.holds else self._strikes.get(hand, 0) + 1
            self._strikes[hand] = strikes
            if strikes == STRIKES:
                self._not_until[hand.id] = time.monotonic() + NOT_AGAIN_S
                await team.let_go(hand)
        self._strikes = {h: n for h, n in self._strikes.items() if h in team.hands}
        if joining := [hand for hand in ready if hand.id in best.holds]:
            await team.admit(joining)
            left = {hand.id: hand.lost for hand in joining if hand not in team.hands}
            until = time.monotonic() + NOT_AGAIN_S
            self._not_until |= {mac: until for mac, e in left.items() if e and e.code == "no_way"}


@dataclass(eq=False)
class Candidate:
    """A Mac that's free, and too small for all of the model."""

    place: Place
    room_gb: float
    speed: float = 1.0


def _work(base_model: str, rank: int) -> Work | None:
    shape = models.shape_of(base_model)
    if shape is None:
        return None
    tokens, groups = A_STEP
    return Work(
        layers=shape.layers,
        layer_gb=shape.layer_gb,
        words_gb=shape.words_gb,
        tied=shape.tied,
        adapter_bytes=4 * rank * 20 * shape.width * shape.layers,  # about 20 x width in and out
        across_bytes=2 * shape.width,
        tokens=tokens,
        groups=groups,
    )


def could_hold(base_model: str, rank: int, rooms_gb: list[float]) -> Plan:
    """Whether they could, if all of them were as fast as each other."""
    work = _work(base_model, rank)
    if work is None or not rooms_gb:
        return Plan(why="PostLab can't share this model out.")
    return plan([Mac(str(i), room, 1.0, LINK) for i, room in enumerate(rooms_gb)], work)


async def split(base_model: str, rank: int, macs: list[Candidate]) -> list[Hand]:
    """None: they can't hold it. Closes the connections to those it doesn't need."""
    work = _work(base_model, rank)
    numbers = work.layer_gb * 2**31 * work.layers  # 4 bits each

    async def time_it(mac: Candidate) -> bool:
        try:
            mac.speed = await mac.place.measure() * TIMED_WIDTH**2 / numbers
        except APIError:  # it's busy by now, or gone
            return False
        return True

    there = await asyncio.gather(*(time_it(mac) for mac in macs))
    ready = {mac.place.id: mac for mac, ok in zip(macs, there, strict=True) if ok}
    found = plan([Mac(i, m.room_gb, m.speed, LINK) for i, m in ready.items()], work)
    for mac in macs:
        if mac.place.id not in found.holds:
            await mac.place.close()
    return [
        Hand(ready[i].place, layers, speed=ready[i].speed * work.layers)
        for i, layers in found.holds.items()
    ]
