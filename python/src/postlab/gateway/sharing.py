"""Which Macs train a run together. For a model that one can hold it's worked out after every step,
from how fast they really were (SPEC-shared-batches). For one that's too big, before the run begins:
the Macs are timed, and get as many layers as they deserve (SPEC-split-model)."""

from __future__ import annotations

import asyncio
import math
import re
import secrets
import time
from dataclasses import dataclass, replace

from postlab import _types as types
from postlab import models, progress
from postlab._client import APIError
from postlab.gateway.place import Place
from postlab.gateway.plan import Mac, Plan, Work, plan
from postlab.gateway.team import GROUPS_EACH, Hand, Team

LINK = 10e6  # bytes a second, until it's measured
STRIKES = 3  # steps in a row for which another plan was better: then it's changed
NOT_AGAIN_S = 10 * 60.0


TIMED_WIDTH = 2048  # of the layer that the engine times: so many numbers in, and out
A_STEP = 4096, 8  # tokens and groups, before anything is known about the script


def known(place: Place, room_gb: float, speed: float) -> Mac:
    """``speed``: if it was never measured with this model."""
    facts = place.facts
    return Mac(
        place.id,
        room_gb,
        facts.speed or speed,
        facts.link or LINK,
        join_s=facts.join_s or 0.0,
        stays=1.0 if facts.stays is None else facts.stays,
        helped=facts.helped or 0.0,
    )


class Sharing:
    """What a run's Macs do for each other, worked out again after every step."""

    def __init__(self, base_model: str = "") -> None:
        self.shape = models.shape_of(base_model)
        self.plan: Plan | None = None  # the newest, of Macs that are there
        self.no_more = ""  # why, if another one wouldn't help
        self.writes = False  # the run asks for answers too
        self._strikes = 0  # steps in a row for which another plan was better
        self._not_until: dict[str, float] = {}  # by ID: Macs that made it slower
        self._said: str | None = ""  # why it's only one. None: it was several

    def no_use(self) -> set[str]:
        now = time.monotonic()
        return {mac for mac, until in self._not_until.items() if until > now}

    def not_soon(self, mac: str) -> None:
        self._not_until[mac] = time.monotonic() + NOT_AGAIN_S

    def with_these(
        self, team: Team, more: list[Hand], steps: int, others: list[Mac] = ()
    ) -> Plan | None:
        """``more``: Macs that have loaded their layers. ``others``: that haven't. ``steps``: that
        are left."""
        step, first = team.last, team.hands[0]
        if not step.examples or not first.speed:
            return None
        usual = team.usual() / team.count

        whole = (0, team.count)

        def about(hand: Hand) -> Mac:
            there, facts = hand in team.hands, hand.place.facts
            mac = known(hand.place, math.inf, usual)
            return replace(
                mac,
                speed=(hand.speed / team.count) if hand.speed else mac.speed,
                link=hand.link or (math.inf if there else facts.link or LINK),
                join_s=0.0,  # it has them already
                loaded=hand.loaded or whole,
                has=(hand.layers or whole) if there else None,
            )

        macs = [about(h) for h in [*team.hands, *more]]
        for mac in others:
            macs.append(replace(mac, speed=usual if math.isnan(mac.speed) else mac.speed))
        self.macs, self.work = (
            macs,
            Work(
                layers=team.count,
                layer_gb=self.shape.layer_gb if self.shape else 0.0,
                words_gb=self.shape.words_gb if self.shape else 0.0,
                tied=self.shape.tied if self.shape else True,
                adapter_bytes=team.adapter_bytes,
                across_bytes=team.across_bytes,
                tokens=step.tokens,
                groups=min(step.examples, GROUPS_EACH * len(macs)),
                steps=steps,
                state_bytes=team.adapter_bytes * (3 if team.stepped else 1),  # Adam's memory of it
                writes=self.writes and bool(team.writers),
            ),
        )
        return plan(macs, self.work, first.id if first in team.writers else None)

    def wants_another(self, team: Team, coming: list[Hand], steps: int) -> bool:
        """Whether one more would help, if it's like the first one."""
        ideal = [Mac("unknown", math.inf, math.nan, LINK)]
        best = self.with_these(team, coming, steps, ideal)
        self.no_more = best.why if best is not None else ""
        return best is not None and "unknown" in best.holds

    def layers_for(
        self, team: Team, coming: list[Hand], steps: int, place: Place
    ) -> types.Layers | None:
        """Which ones this Mac should have. None: it wouldn't help."""
        room = math.inf if place.facts.room_gb is None else place.facts.room_gb
        best = self.with_these(team, coming, steps, [known(place, room, math.nan)])
        return best.holds.get(place.id) if best is not None else None

    async def between_steps(self, team: Team, ready: list[Hand], steps: int) -> None:
        """``ready``: Macs that have their layers and a measured way to the others."""
        ready = [hand for hand in ready if hand.id not in self.no_use()]
        self.plan = best = self.with_these(team, ready, steps)
        if best is None:
            return
        joining = [hand for hand in ready if hand.id in best.holds]
        for hand in ready:
            if hand not in joining:
                self.not_soon(hand.id)
        now = {h.id: h.layers or (0, team.count) for h in team.hands}
        self._strikes = self._strikes + 1 if best.holds != now else 0
        if not joining and self._strikes < STRIKES:  # one slow step isn't a reason to change
            return
        self._strikes = 0
        for hand in [h for h in team.hands if h.id not in best.holds]:
            self.not_soon(hand.id)
        await team.arrange(joining, best.holds)
        if any(hand not in team.hands for hand in joining):
            return  # it was made for one that has left
        for hand in [h for h in team.hands if h.id not in best.holds]:
            await team.let_go(hand)

    def of_step(self, team: Team, step: int, base_model: str) -> progress.Trained | None:
        """For the run's page: what the last step was, right after it. None: nothing new."""
        why = (self.plan.why if self.plan is not None else "") or self.no_more
        last, first = team.last, team.last.macs[0]
        if len(last.macs) < 2:
            said, self._said = self._said, re.sub(r"[\d.]+", "", why)
            return None if said == self._said else progress.Trained(step=step, why=why or None)
        self._said = None
        whole = sum(did.work for did in last.macs) or 1.0
        speed, shape = first.hand.speed, models.shape_of(base_model) if team.parted else None

        def about(layers: tuple[int, int]) -> float:
            words = (layers[0] == 0) + (layers[1] == shape.layers)
            return round((layers[1] - layers[0]) * shape.layer_gb + words * shape.words_gb, 2)

        return progress.Trained(
            step=step,
            macs=[
                progress.MacTrained(
                    name=did.hand.place.name,
                    id=did.hand.id,
                    share=round(did.work / whole, 4),
                    seconds=None if did.seconds is None else round(did.seconds, 3),
                    layers=(did.hand.layers or (0, team.count)) if team.parted else None,
                    gb=about(did.hand.layers or (0, team.count)) if shape else None,
                    bytes_per_s=did.hand.link and round(did.hand.link),
                )
                for did in last.macs
            ],
            tokens=last.tokens,
            of_layers=team.count if team.parted else None,
            seconds=round(last.computing + last.adding_up, 3),
            alone_s=round(whole / speed, 3) if speed and team.writers else None,
            why=why or None,
        )


@dataclass(eq=False)
class Candidate:
    """A Mac that's free, and too small for all of the model."""

    place: Place
    speed: float = 1.0

    @property
    def mac(self) -> Mac:
        return replace(known(self.place, self.place.facts.room_gb or 0.0, 1.0), speed=self.speed)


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


class NotAll(Exception):
    """One of several Macs said no, so none of them is taken."""


async def take_all(places: list[Place]) -> None:
    """All of them for one run, or none: else two runs that want the same Macs could each wait for
    what the other one has, forever."""
    ticket = secrets.token_hex(8)

    async def take(place: Place) -> str | None:
        try:
            await place.hold(ticket)
        except TimeoutError:
            return f"{place.name} doesn't answer."
        except APIError as e:
            return f"{place.name}: {e.message}"
        return None

    said_no = [no for no in await asyncio.gather(*(take(p) for p in places)) if no]
    if said_no:
        await asyncio.gather(*(p.close() for p in places))
        raise NotAll(f"The run needs {len(places)} Macs at once. {said_no[0]}")


async def split(base_model: str, rank: int, macs: list[Candidate]) -> list[Hand]:
    """The Macs are kept for the run. None: they can't hold it. Closes the connections to those it
    doesn't need."""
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
    found = plan([mac.mac for mac in ready.values()], work)
    for mac in macs:
        if mac.place.id not in found.holds:
            await mac.place.close()
    await take_all([ready[i].place for i in found.holds])
    return [
        Hand(ready[i].place, layers, speed=ready[i].speed * work.layers)
        for i, layers in found.holds.items()
    ]
