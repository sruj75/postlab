"""Whose turn it is when there are fewer Macs than runs."""

import asyncio
import secrets
from types import SimpleNamespace

import pytest

from postlab._refused import Refused
from postlab.network import Computer, Need, Network, network
from postlab.network.network import NoMacNow
from postlab.network.team import Hand


class Place:
    """A Mac on which every session begins at once."""

    def __init__(self, id):
        self.id = self.name = id
        self.patience_s, self.worked = 0, None

    async def info(self):
        return SimpleNamespace(chip="Apple M2", memory_gb=8)

    async def create(self, _):
        return SimpleNamespace(session_id="s", model_info={})

    async def end(self, _):
        pass

    async def close(self):
        pass


class User:
    """A run, as Network sees it."""

    def __init__(self, script, goes_on=None):
        self.lora: dict = {}
        self.script, self.base_model, self.goes_on = script, "Qwen/Qwen3-0.6B", goes_on
        self.computer, self.quiet_s, self.over, self.told = Computer(self), None, False, []

    def need(self):
        return Need(self.base_model)

    def belongs_with(self, other):
        return self.script == other.script

    def goes_on_from(self, other):
        return self.goes_on is other

    async def fails(self, _):
        pass

    def begins(self, _):
        pass

    async def gives_up(self, _):
        return False

    def tell(self, event):
        self.told.append(event.reason)

    def is_at(self, *_):
        pass


@pytest.fixture
def one_mac(tmp_path, monkeypatch):
    """A Network with one Mac."""
    monkeypatch.setattr(network, "WAIT_S", 0.05)
    there = Network(tmp_path / "speeds.json")
    there.gets_help = False

    async def find(need, _only, _said_no):
        if need.taken:
            raise NoMacNow("It's busy.")
        return [Hand(Place("a"))]

    there.find = find
    return there


async def settles(there, user):
    there.add(user.computer)
    user.computer.start(there.speeds.file.with_name(secrets.token_hex(4)), None)
    await there.settle(user.computer)
    return user


async def waits(there, user):
    there.add(user.computer)
    user.computer.start(there.speeds.file.with_name(secrets.token_hex(4)), None)
    task = asyncio.create_task(there.settle(user.computer))
    await asyncio.sleep(0.2)
    assert user.computer.waits_for == "It's busy." and user.told == ["no_mac"]
    return task


def test_a_quiet_run_lends_its_mac_to_one_it_belongs_with(one_mac):
    async def work():
        first = await settles(one_mac, User("mine"))
        second = await waits(one_mac, User("mine"))  # the first is under way
        first.quiet_s = network.QUIET_S + 1
        await second
        assert first.computer.lent and first.computer.macs == []
        assert first.told == ["lent"]
        await one_mac.close()

    asyncio.run(work())


def test_but_not_to_another_script_and_not_at_once(one_mac):
    async def work():
        first = await settles(one_mac, User("mine"))
        first.quiet_s = network.QUIET_S + 1
        other = await waits(one_mac, User("yours"))
        other.cancel()
        first.quiet_s = network.QUIET_S - 1
        second = await waits(one_mac, User("mine"))
        second.cancel()
        # One that goes on from the first's saved state is what the script does next.
        await settles(one_mac, User("mine", goes_on=first))
        assert first.computer.lent
        await one_mac.close()

    asyncio.run(work())


def test_a_run_that_was_stopped_waits_no_longer(one_mac):
    async def work():
        await settles(one_mac, User("mine"))
        user = User("yours")
        task = await waits(one_mac, user)
        user.computer.stop("You stopped it.")
        with pytest.raises(Refused, match="You stopped it"):
            await asyncio.wait_for(task, 1)
        await one_mac.close()

    asyncio.run(work())
