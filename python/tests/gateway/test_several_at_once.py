"""Runs that need several Macs at once get all of them, or none (SPEC-network)."""

import asyncio
import random

import pytest
import tinker

from postlab import _types as types
from postlab._client import APIError
from postlab._refused import Refused
from postlab.engine import errors
from postlab.engine.hold import Hold
from postlab.network import network
from postlab.network.network import NoMacNow
from postlab.network.place import Place
from postlab.network.sharing import NotAll, take_all

from ..conftest import KEY
from .conftest import until
from .test_saving import trainer
from .test_together import train

FAST = 1 / 2000  # how long everything takes here, compared to real life


class Mac:
    def __init__(self):
        self.hold, self.runs, self.taken = Hold(), None, 0


class Near(Place):
    """The way to a Mac, with the engine's own rule and nothing else behind it."""

    def __init__(self, mac, person, number):
        super().__init__("http://127.0.0.1:1", KEY, f"Mac {number}", f"mac-{number}")
        self.mac, self.person = mac, person

    async def _send(self, method, path, response, body, **kw):
        await asyncio.sleep(random.uniform(0.05, 0.3) * FAST)
        try:
            return self.answer(path)
        except errors.APIError as e:
            raise APIError(e.status, e.code, e.message) from None

    def answer(self, path):
        mac, me = self.mac, (self.person, self._ticket)
        if mac.runs is not None:
            raise APIError(409, "busy", "This host is already running a session.")
        if path == "/v1/hold":
            mac.hold.take(*me)
            return types.Ok(ok=True)
        mac.hold.check(*me)
        mac.runs, mac.taken = me[0], mac.taken + 1
        mac.hold.let_go(*me)
        return types.CreateSessionResponse(session_id="s", model_info={})

    async def let_go(self):
        if self._ticket:
            ticket = self._ticket
            self._kept()
            self.mac.hold.let_go(self.person, ticket)


async def run(person, macs, tries):
    while True:
        tries[person] += 1
        places = [Near(mac, person, i) for i, mac in enumerate(macs)]
        random.shuffle(places)
        try:
            await take_all(places)
        except NotAll as e:
            await asyncio.sleep(network.SomebodyWasFaster(str(e)).wait_s * FAST)
            continue
        # Once all said yes, nothing comes between.
        await asyncio.gather(
            *(p.create(types.CreateSessionRequest(base_model="m")) for p in places)
        )
        assert {mac.runs for mac in macs} == {person}
        await asyncio.sleep(2 * FAST)
        for mac in macs:
            mac.runs = None
        return


class NoNetwork:
    def __init__(self, **_):
        pass

    async def aclose(self):
        pass


def test_two_people_who_want_the_same_four_macs_a_thousand_times(monkeypatch):
    monkeypatch.setattr("postlab.network.place.httpx.AsyncClient", NoNetwork)

    async def go():
        most = 0
        for _ in range(1000):
            macs, tries = [Mac() for _ in range(4)], {"rahul": 0, "priya": 0}
            async with asyncio.timeout(10):
                await asyncio.gather(*(run(who, macs, tries) for who in tries))
            assert [mac.taken for mac in macs] == [2] * 4
            most = max(most, *tries.values())
        return most

    assert asyncio.run(go()) < 40


def test_all_or_none(macs):
    """With real engines."""
    several = macs(3)
    engines = [e.engine for e in several.engines]

    async def go():
        await take_all([several.place(0), several.place(1)])
        with pytest.raises(NotAll, match="needs 2 Macs at once. Mac 1: This host is about to"):
            await take_all([several.place(2), several.place(1)])
        return [e.hold.on for e in engines]

    assert asyncio.run(go()) == [True, True, False]


def test_a_run_tries_again_after_another_was_faster(macs, monkeypatch):
    monkeypatch.setattr(network, "AFTER_A_NO_S", (0.2, 0.3))
    one = macs(1)
    find, asked = one.find, []

    async def second_time(*about):
        asked.append(1)
        if len(asked) == 1:
            raise network.SomebodyWasFaster("The run needs 2 Macs at once. Mac 1: busy.")
        return await find(*about)

    one.network.find = second_time
    client = trainer(one)
    train(client, 1)
    assert len(asked) == 2
    until(lambda: one.progress("step"))
    assert one.progress("waiting")[0]["why"].startswith("The run needs 2 Macs")


def test_a_run_that_waits_goes_on_waiting_when_every_mac_is_offline(macs):
    one = macs(1)
    find, says = one.find, [NoMacNow("It's full."), Refused("It's offline.")] * 2
    said = []

    async def now(*about):
        if says:
            said.append(str(says[0]))
            raise says.pop(0)
        return await find(*about)

    one.network.find = now
    train(trainer(one), 1)
    assert said == ["It's full.", "It's offline."] * 2
    says = [Refused("It's offline.")]  # nobody is there to begin with
    with pytest.raises(tinker.RequestFailedError, match="It's offline."):
        trainer(one)
