"""Which Macs a run gets, from what the app says of them (SPEC-connections, SPEC-planner)."""

import asyncio
import time

import pytest

from postlab import models, progress
from postlab._refused import Refused
from postlab.network import Macs, Need, Network, network
from postlab.network.network import NoMacNow
from postlab.network.pick import OwnMac
from postlab.network.sharing import NotAll

from .conftest import mac

SMALL, BIG = "Qwen/Qwen3-0.6B", "Qwen/Qwen3-32B"


@pytest.fixture
def net(tmp_path):
    return Network(tmp_path / "speeds.json")


def says(net, *macs, new=False, **about):
    net.hear(Macs(version="0.5.0", new=new, macs=macs, **about))


def finds(net, need=None, only=None, said_no=None):
    return asyncio.run(net.find(need or Need(SMALL), only, said_no or {}))


def one(*about, **more):
    (hand,) = finds(*about, **more)
    return hand.place


@pytest.fixture
def took(monkeypatch):
    """Instead of timing them: the Macs that would share a model out."""
    took = []

    async def split(_model, _rank, macs):
        took.append([mac.place.name for mac in macs])
        return ["hands"]

    monkeypatch.setattr(network, "split", split)
    return took


def test_the_best_mac_and_the_next_when_that_one_refuses(net):
    says(net, mac("a"), mac("b", max_model_gb=12.0))
    best = one(net)
    assert (best.id, best.name, best.url, best.key) == ("b", "Mac b", "http://a", "k")
    assert one(net, said_no={"b": "busy"}).id == "a"
    why = "No Mac could take this job. Mac b: busy with a job. Mac a: on battery."
    with pytest.raises(NoMacNow) as e:  # as far as we know they're free, so it's worth waiting
        finds(net, said_no={"b": "busy", "a": "on_battery"})
    assert str(e.value) == why


def test_what_the_plan_has_to_know_of_it(net):
    gb = models.weights_gb(SMALL)
    says(net, mac("a", room_gb=5.3, helped_h=2.0, has_gb={models.file_for(SMALL): gb - 0.3}))
    net.speeds.saw("a", SMALL, 97.0, 1.0)
    facts = one(net).facts
    assert (facts.room_gb, facts.speed, facts.link) == (5.3, 97.0, None)
    assert (facts.stays, facts.helped) == (0.8, 2.0)
    assert facts.join_s == pytest.approx(30.0)


def test_a_mac_whose_way_has_just_gone_is_left_out(net):
    gone = mac("b", max_model_gb=12.0).model_copy(update={"url": None})
    says(net, mac("a"), gone)
    assert one(net).id == "a" and net.helper(Need(SMALL), False).id == "a"


def test_nobody_is_there(net):
    says(net)
    with pytest.raises(Refused, match=r"^No other Mac is online\.$") as e:
        finds(net)
    assert not isinstance(e.value, NoMacNow)
    assert asyncio.run(net.rooms_gb()) == [] and net.helper(Need(SMALL), False) is None


def later(net, what, *macs, **about):
    """What's found, and how long it took, if the app says this a moment later."""

    async def go():
        asking, began = asyncio.ensure_future(what()), time.monotonic()
        await asyncio.sleep(0.2)
        says(net, *macs, **about)
        return await asking, time.monotonic() - began

    return asyncio.run(go())


def test_it_waits_for_the_first_macs_to_be_heard_from(tmp_path):
    for before in ({}, {"new": True}):
        net = Network(tmp_path / "speeds.json")
        if before:
            says(net, mac("a", online=False), **before)
        (hand,), took = later(net, lambda net=net: net.find(Need(SMALL), None, {}), mac("a"))
        assert hand.id == "a" and 0.2 <= took < 5
        assert later(net, net.rooms_gb, mac("a"), new=True)[0] == [6.0]


def test_it_gets_the_mac_that_our_last_run_has_just_left(net, monkeypatch):
    monkeypatch.setattr(network, "FREE_WITHIN_S", 5.0)
    says(net, mac("a", busy=True, yours=True))
    (hand,), took = later(net, lambda: net.find(Need(SMALL), None, {}), mac("a"))
    assert hand.id == "a" and took < 4
    # Somebody else's run isn't waited for, and neither is one that we've yet to finish.
    ours = mac("a", busy=True, yours=True).model_copy(update={"holds_ours": True})
    for busy in (mac("a", busy=True), ours):
        says(net, busy)
        began = time.monotonic()
        with pytest.raises(NoMacNow):
            finds(net)
        assert time.monotonic() - began < 1


def test_quitting_ends_the_wait(net):
    async def go():
        asking = asyncio.ensure_future(net.find(Need(SMALL), None, {}))
        await asyncio.sleep(0.05)
        net.quit()
        async with asyncio.timeout(1):
            await asking

    with pytest.raises(Refused, match="PostLab was quit."):
        asyncio.run(go())


def test_a_saved_state_is_used_on_the_mac_that_has_it(net):
    says(net, mac("a", busy=True), mac("b", max_model_gb=12.0), mac("c", online=False))
    assert one(net, only="a").id == "a"  # it says itself if it's busy
    for other, why in (
        ("c", "This saved state is on Mac c, which is offline."),
        ("d", "The Mac that has this saved state isn't in PostLab any more."),
    ):
        with pytest.raises(Refused) as e:
            finds(net, only=other)
        assert str(e.value) == why and not isinstance(e.value, NoMacNow)


def test_the_biggest_model_that_each_mac_takes(net):
    mine = mac("c", max_model_gb=48.0).model_copy(update={"this_mac": True})
    says(net, mac("a", busy=True), mac("b", max_model_gb=12.0), mine, mac("d", online=False))
    assert asyncio.run(net.rooms_gb()) == [6.0, 12.0]


def test_the_macs_of_other_runs_are_left_out_and_a_busy_one_is_worth_waiting_for(net):
    says(net, mac("a"), mac("b", busy=True), mac("c", max_model_gb=0.5))
    with pytest.raises(NoMacNow) as e:
        finds(net, Need(SMALL, taken=["a"]))
    assert str(e.value) == (
        "No Mac could take this job. Mac a: has another run of yours. Mac b: busy with a job. "
        "Mac c: not enough memory for this model."
    )
    with pytest.raises(Refused) as e:
        finds(net, Need(SMALL, not_on=["a", "b"]))
    assert not isinstance(e.value, NoMacNow) and "Mac b: didn't keep this run" in str(e.value)


def test_a_model_too_big_for_every_mac_names_the_biggest_that_fits(net):
    says(net, mac("a"))
    with pytest.raises(Refused, match="have room.*online now is Qwen/Qwen3-4B-Instruct"):
        finds(net, Need("Qwen/Qwen3-14B"))


def test_a_model_too_big_for_every_mac_is_shared_out(net, took):
    """A 32B needs 18 GB when it's shared out. Three of these have room for 17."""
    macs = [mac(letter, max_model_gb=9.0) for letter in "abcd"]
    says(net, *macs)
    assert finds(net, Need(BIG)) == ["hands"] and took == [["Mac a", "Mac b", "Mac c", "Mac d"]]
    macs[1].says.busy = True
    says(net, *macs)
    with pytest.raises(NoMacNow, match="It takes several Macs together, and some are busy"):
        finds(net, Need(BIG))
    with pytest.raises(Refused, match="all Macs together have room") as e:
        finds(net, Need(BIG, not_on=["a", "b"]))
    assert not isinstance(e.value, NoMacNow)


def test_another_was_faster_with_one_of_them(net, monkeypatch):
    async def split(*_):
        raise NotAll("The run needs 2 Macs at once. Mac a: busy.")

    monkeypatch.setattr(network, "split", split)
    says(net, *(mac(letter, max_model_gb=9.0) for letter in "abcd"))
    with pytest.raises(network.SomebodyWasFaster, match="needs 2 Macs at once") as e:
        finds(net, Need(BIG))
    assert 1.0 <= e.value.wait_s <= 6.0


def test_macs_whose_owners_need_the_memory_may_share_it_out_meanwhile(net, took):
    """It would fit each of them alone, but what's free isn't enough, and may never be."""
    macs = [mac(letter, max_model_gb=12.0, room_gb=5.2) for letter in "ab"]
    need = Need("Qwen/Qwen3-8B", rank=8)
    says(net, *macs)
    assert finds(net, need) == ["hands"] and took == [["Mac a", "Mac b"]]
    # One that is only busy is waited for.
    says(net, *macs, mac("c", max_model_gb=12.0, busy=True))
    with pytest.raises(NoMacNow, match="busy with a job.$"):
        finds(net, need)
    assert len(took) == 1


def test_the_users_own_mac_only_if_it_must_be_and_they_agree(net, took):
    """Qwen 3 8B takes about 9 GB, and more if it's shared out."""

    def ask(rooms, own=None, allowed=False, free=True, most=None):
        macs = [mac(f"m{i}", max_model_gb=most or r, room_gb=r) for i, r in enumerate(rooms)]
        mine = own and OwnMac(id="own", url="http://b", key="k", free=free, room_gb=own)
        says(net, *macs, own=mine, own_for=["j_1"] if allowed else ["j_2"])
        return finds(net, Need("Qwen/Qwen3-8B", run="j_1", rank=8))

    with pytest.raises(network.NeedsOwnMac, match="It will be slow to use meanwhile"):
        ask([5.2], own=5.2)
    ask([5.2], own=5.2, allowed=True)
    ask([5.2, 5.2], own=5.2, allowed=True)
    assert took == [["Mac m0", "This Mac"], ["Mac m0", "Mac m1"]]  # not when they can without it
    with pytest.raises(Refused, match="all Macs together have room") as e:
        ask([2.0], own=2.0)
    assert not isinstance(e.value, NoMacNow)
    with pytest.raises(NoMacNow, match="some are busy"):
        ask([5.2], own=5.2, allowed=True, free=False)
    # One of them could hold it, once its owner's apps need less: nobody is asked for more then.
    took.clear()
    ask([5.2, 5.2], most=12.0)
    assert took == [["Mac m0", "Mac m1"]]
    for own in (None, 5.2):
        with pytest.raises(NoMacNow, match="too little free memory right now.$"):
            ask([5.2], own=own, most=12.0)


def test_an_idle_mac_to_help_with_a_run(net):
    says(net, mac("a"), mac("b", room_gb=0.4), mac("c", helping=True))
    assert net.helper(Need(SMALL, tokens=5e4), False).id == "a"
    assert net.helper(Need(SMALL, not_on={"a"}), False) is None
    assert net.helper(Need(SMALL, not_on={"a"}), True).facts.room_gb == 0.4


def test_how_fast_its_macs_were(net):
    def step(tokens, mac_s):
        return progress.Step(step=1, tokens=tokens, lr=1e-4, elapsed_s=1.0, mac_s=mac_s)

    net.saw(SMALL, "a", step(200, 2.0), None)
    assert net.speeds.of("a", SMALL) == 100.0
    net.saw(SMALL, "a", step(200, None), None)  # its PostLab doesn't say how long it worked
    net.saw(SMALL, "a", step(200, 2.0), progress.Trained(step=1, why="It's fast enough."))
    assert net.speeds.of("a", SMALL) == 100.0
    # Several Macs' work: each one's share.
    macs = [
        progress.MacTrained(name="A", id="a", share=0.25, seconds=1.0, bytes_per_s=5e6),
        progress.MacTrained(name="B", id="b", share=0.75, seconds=2.0),
    ]
    net.saw(SMALL, "a", step(400, 3.0), progress.Trained(step=2, macs=macs, tokens=400))
    assert (net.speeds.of("a", SMALL), net.speeds.of("b", SMALL)) == (100.0, 150.0)
    assert (net.speeds.link("a"), net.speeds.link("b")) == (5e6, None)
