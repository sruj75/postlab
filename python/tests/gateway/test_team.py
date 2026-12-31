"""Several Macs train one run, and it ends with the weights of one Mac (SPEC-shared-batches,
SPEC-split-model). Real engines, each behind its own way there, which can be cut."""

import asyncio
import functools
import itertools
import random
import time
from types import SimpleNamespace

import pytest
import torch

from postlab import _types as types
from postlab._client import APIError
from postlab.engine.errors import APIError as EngineError
from postlab.engine.mail import NoWay, Post
from postlab.engine.part import Relay
from postlab.engine.together import Together
from postlab.gateway.place import LOST, Place
from postlab.gateway.team import Hand, Team

from ..conftest import KEY, SLOW, EngineServer
from ..engine.conftest import datum
from .conftest import BASE, Leaves, Wire

COUNT = 6
CREATE = types.CreateSessionRequest(base_model=BASE, rank=4, seed=1)
WHOLE = None
SPLITS = {
    "2 parts": [(0, 3), (3, 6)],
    "3 parts": [(0, 2), (2, 4), (4, 6)],
    "a copy of one part": [(0, 3), (3, 6), (3, 6)],
    "overlapping": [(0, 4), (1, 6), (0, 2), (4, 6)],
    "5 parts": [(0, 1), (1, 2), (2, 4), (4, 5), (5, 6)],
    "8 Macs": [(0, 2), (0, 2), (0, 3), (2, 4), (3, 6), (3, 5), (4, 6), (5, 6)],
}


class Mac:
    def __init__(self, folder, i):
        self.app = Leaves(folder / f"mac-{i}", COUNT)
        self.server = EngineServer(app=self.app)
        self.wire = Wire(self.server.port)
        self.engine, self.i = self.server.engine, i
        self.app.cut = self.wire.cut

    def leaves_at(self, call, nth=1, moment="before"):
        self.app.call, self.app.nth, self.app.moment = call, nth, moment

    def hand(self, layers=WHOLE):
        place = Place(f"http://127.0.0.1:{self.wire.port}", KEY, f"Mac {self.i}", f"mac-{self.i}")
        place.patience_s = 0.3
        return Hand(place, layers)

    @property
    def weights(self):
        return {k: v.clone() for k, v in self.engine.session.adapter_weights().items()}

    def close(self):
        self.wire.cut()
        self.server.stop()


@pytest.fixture
def macs(tmp_path):
    made = []

    def make(count):
        new = [Mac(tmp_path, len(made) + i) for i in range(count)]
        made.extend(new)
        return new

    yield make
    for mac in made:
        mac.close()


def in_a_loop(test):
    @functools.wraps(test)
    def run(*args, **kwargs):
        asyncio.run(asyncio.wait_for(test(*args, **kwargs), 60))

    return run


def batch(step, n=16):
    rng = random.Random(step)
    data = [datum([rng.randrange(1, 60) for _ in range(rng.randrange(4, 20))], 2) for _ in range(n)]
    return types.ForwardBackwardRequest(data=data, loss_fn="cross_entropy")


# With ten times as much, one Mac that only cuts its batches differently drifts away too.
ADAM = types.AdamParams(learning_rate=1e-3, grad_clip_norm=0.5)


async def begin(macs, layers=None):
    gone = []
    layers = layers or [WHOLE] * len(macs)
    hands = [m.hand(held) for m, held in zip(macs, layers, strict=True)]
    team = Team(hands, gone.append)
    team.went = gone
    await team.create(CREATE)
    team.be_patient(0.3)
    return team


async def train(team, steps):
    losses = []
    for i in steps:
        first = await team.batch(batch(i, 12), False)
        await team.batch(batch(100 + i, 3), True)  # nothing of this counts
        second = await team.batch(batch(50 + i, 5), False)
        losses += [out.metrics["loss:sum"] for out in (first, second)]
        await team.optim_step(ADAM)
    return losses


@pytest.fixture(scope="module")
def alone(tmp_path_factory):
    """One Mac's losses and weights after 6 steps, and after 20."""
    mac = Mac(tmp_path_factory.mktemp("alone"), 0)

    async def go():
        team = await begin([mac])
        losses = await train(team, range(6))
        six = mac.weights
        losses += await train(team, range(6, 20))
        return losses, {6: six, 20: mac.weights}

    yield asyncio.run(go())
    mac.close()


def same(macs, alone, steps):
    losses, weights = alone[0], alone[1][steps]
    for mac in macs:
        for name, tensor in mac.weights.items():
            torch.testing.assert_close(tensor, weights[name], atol=5e-6, rtol=0)
    return pytest.approx(losses[: 2 * steps], abs=1e-3)


@pytest.mark.parametrize("count", [2, 3, 5, 8])
@in_a_loop
async def test_sharing_batches_gives_the_weights_of_one_mac(macs, alone, count):
    macs = macs(count)
    team = await begin(macs)
    assert await train(team, range(20)) == same(macs, alone, 20)
    assert all(h.did == 0 and h.speed for h in team.hands)  # everybody had something to do
    assert team.last.examples == 17 and team.worked > 0


@pytest.mark.parametrize("layers", SPLITS.values(), ids=SPLITS.keys())
@in_a_loop
async def test_a_split_model_gets_the_weights_of_one_mac(macs, alone, layers, monkeypatch):
    forward = Relay.forward

    def slowly(self, group, its, data, *how):  # so that nobody is done before all have some
        time.sleep(0.003 * len(data) * (its[1] - its[0]))
        return forward(self, group, its, data, *how)

    monkeypatch.setattr(Relay, "forward", slowly)
    monkeypatch.setattr("postlab.gateway.team.LATENCY_S", 0.001)
    macs = macs(len(layers))
    team = await begin(macs, layers)
    assert await train(team, range(6)) == same(macs, alone, 6)
    assert team.split and all(h.speed for h in team.hands)


@in_a_loop
async def test_a_slow_mac_gets_less_to_do(macs, alone, monkeypatch):
    macs = macs(3)
    forward, did = Relay.forward, dict.fromkeys(range(3), 0)

    def slowly(self, group, layers, data, *how):
        which = next(m.i for m in macs if m.engine.session is self.session)
        time.sleep(0.02 * SLOW * len(data) * (5 if which == 1 else 1))
        did[which] += len(data)
        return forward(self, group, layers, data, *how)

    monkeypatch.setattr(Relay, "forward", slowly)
    team = await begin(macs)
    assert await train(team, range(6)) == same(macs, alone, 6)
    assert did[1] < 0.6 * min(did[0], did[2])
    assert team.hands[1].speed < 0.5 * team.hands[0].speed


LEAVES = [
    ("part", 1),
    ("part", 6),
    ("add_up", 2),
    ("optim_step", 2),
]


@pytest.mark.parametrize("moment", ["before", "during", "after"])
@pytest.mark.parametrize("call, nth", LEAVES)
@in_a_loop
async def test_a_mac_leaves_and_the_others_do_its_work(macs, alone, call, nth, moment):
    macs = macs(3)
    team = await begin(macs)
    macs[1].leaves_at(call, nth, moment)
    assert await train(team, range(6)) == same([macs[0], macs[2]], alone, 6)
    assert [h.id for h in team.went] == ["mac-1"] and len(team.hands) == 2


@pytest.mark.parametrize("moment", ["before", "during", "after"])
@pytest.mark.parametrize("call, nth", [*LEAVES, ("settle", 3)])
@in_a_loop
async def test_a_mac_leaves_whose_layers_another_one_has(
    macs, alone, call, nth, moment, monkeypatch
):
    # All equally fast. Else one of them might get nothing to do, and never come to that call.
    monkeypatch.setattr(Hand, "speed", property(lambda _: 100.0, lambda *_: None))
    macs = macs(3)
    team = await begin(macs, [WHOLE, (0, 4), (2, 6)])  # the last two go together
    macs[2].leaves_at(call, nth, moment)
    assert await train(team, range(6)) == same(macs[:2], alone, 6)
    assert [h.id for h in team.went] == ["mac-2"]


@in_a_loop
async def test_a_mac_that_was_slow_at_first_gets_another_try(macs):
    macs = macs(2)
    team = await begin(macs)
    await train(team, range(1))
    slow = team.hands[1]
    slow.speed = at_first = team.hands[0].speed / 1000
    await train(team, range(1, 2))
    assert slow.speed > at_first  # it got nothing to do
    slow.speed = team.hands[0].speed / 2
    await train(team, range(2, 3))
    assert team.last.macs[1].work


def test_a_group_comes_to_each_mac_only_once():
    rng = random.Random(0)
    places = [Place("http://127.0.0.1", KEY, id=str(i)) for i in range(4)]
    for _ in range(3000):
        cuts = sorted(rng.sample(range(1, 12), rng.randrange(0, 4)))
        parts = list(itertools.pairwise([0, *cuts, 12]))
        held = [(max(0, a - rng.randrange(4)), min(12, b + rng.randrange(4))) for a, b in parts]
        hands = [Hand(place, layers) for place, layers in zip(places, held, strict=False)]
        team = Team(hands)
        team.count = 12
        for hand in hands:
            hand.speed = rng.choice([None, 10.0, 100.0, 1000.0])
            hand.free_at = time.monotonic() + rng.choice([-1, 0.01, 0.1, 1])
        way = team._that_start([SimpleNamespace(work=100)])[0].way
        assert len({id(hand) for hand, _ in way}) == len(way)
        assert [0, *(b for _, (_, b) in way)] == [*(a for _, (a, _) in way), 12]
        assert all(hand.has(layers) for hand, layers in way)


@in_a_loop
async def test_the_first_mac_leaves(macs, alone):
    macs = macs(3)
    team = await begin(macs)
    await train(team, range(2))
    macs[0].wire.cut()  # while nothing is asked of it
    await train(team, range(2, 6))
    same(macs[1:], alone, 6)


def cut_off(macs, pairs, monkeypatch):
    """Those can't reach each other from now on, though the gateway still reaches both."""
    put, monkey = Post._put, monkeypatch
    monkey.setattr("postlab.engine.mail.CUT_OFF_S", 0.3)

    async def no_way(self, to, name, data):
        me = next(m for m in macs if m.engine.together and m.engine.together.post is self)
        if {me.i, int(to.mac.removeprefix("mac-"))} in pairs:
            raise NoWay
        return await put(self, to, name, data)

    monkey.setattr(Post, "_put", no_way)


@pytest.mark.parametrize(
    "count, pairs, leaves",
    [(2, [{0, 1}], 1), (3, [{0, 1}], 1), (3, [{1, 2}], 2), (3, [{0, 1}, {0, 2}], 0)],
)
@in_a_loop
async def test_two_macs_lose_their_way_to_each_other(
    macs, alone, count, pairs, leaves, monkeypatch
):
    """It stood still forever: both are there, so nobody was missing."""
    macs = macs(count)
    team = await begin(macs)
    await train(team, range(2))
    cut_off(macs, pairs, monkeypatch)
    await train(team, range(2, 6))
    assert [h.id for h in team.went] in ([f"mac-{leaves}"], [f"mac-{3 - leaves}"])
    same([m for m in macs if m.hand().id not in {h.id for h in team.went}], alone, 6)


@in_a_loop
async def test_a_split_model_whose_macs_lose_their_way_has_to_move(macs, monkeypatch):
    macs = macs(2)
    team = await begin(macs, [(0, 3), (3, 6)])
    await train(team, range(1))
    cut_off(macs, [{0, 1}], monkeypatch)
    with pytest.raises(APIError) as e:
        await train(team, range(1, 2))
    assert e.value.code == "no_way" and e.value.code in LOST and team.to_blame == ["mac-1"]


@pytest.mark.parametrize("layers", [[(0, 3), (3, 6)], [WHOLE]], ids=["split", "alone"])
@in_a_loop
async def test_without_a_mac_that_is_needed_the_run_has_to_move(macs, layers):
    macs = macs(len(layers))
    team = await begin(macs, layers)
    macs[-1].leaves_at("part", 3, "during")
    with pytest.raises(APIError) as e:
        await train(team, range(2))
    assert e.value.code in LOST and team.to_blame == [f"mac-{len(macs) - 1}"]
    assert not team.went


@in_a_loop
async def test_macs_join_and_leave_between_steps(macs, alone):
    macs = macs(4)
    team = await begin(macs[:1])
    await train(team, range(2))
    new = [m.hand() for m in macs[1:]]
    for hand in new:
        hand.began(await hand.place.create(CREATE.model_copy(update={"helping": True})))
    await team.admit(new[:2])
    await train(team, range(2, 4))
    await team.let_go(new[0])
    macs[3].leaves_at("copy", 1, "during")
    await team.admit(new[2:])  # leaves while it's getting the weights
    await train(team, range(4, 6))
    same([macs[0], macs[2]], alone, 6)
    assert team.went == [new[0], new[2]]


@in_a_loop
async def test_the_first_mac_leaves_while_another_one_joins(macs, alone):
    macs = macs(3)
    team = await begin(macs[:2])
    await train(team, range(6))
    new = macs[2].hand()
    new.began(await new.place.create(CREATE))
    macs[0].leaves_at("copy", 1, "during")
    await team.admit([new])
    assert [h.id for h in team.hands] == ["mac-1"] and new in team.went
    same(macs[1:2], alone, 6)


@in_a_loop
async def test_a_mac_with_other_weights_is_put_right(macs, alone, monkeypatch):
    macs = macs(3)
    copy, copied = Together.copy, []

    async def counted(self, ask):
        copied.append(ask.sender is None)
        return await copy(self, ask)

    monkeypatch.setattr(Together, "copy", counted)
    team = await begin(macs)
    await train(team, range(3))
    assert not copied
    with torch.no_grad():
        macs[2].engine.session.param_list[0][0, 0] += 1e-3  # as if its chip rounded differently
    await train(team, range(3, 4))
    assert copied == [True, False] or copied == [False, True]
    a, b = macs[0].weights, macs[2].weights
    assert all(torch.equal(a[name], b[name]) for name in a)


@pytest.mark.parametrize("layers", [[(0, 3), (2, 6)], [WHOLE] * 2], ids=["split", "shared"])
@in_a_loop
async def test_numbers_too_large_and_a_full_gpu(macs, alone, monkeypatch, layers):
    macs = macs(2)
    forward, backward, calls = Relay.forward, Relay.backward, []

    def full(self, group, held, data, *how):
        if len(data) > 2:
            raise EngineError(500, "gpu_failed", "The host's GPU gave up.")
        return forward(self, group, held, data, *how)

    def too_large(self, group, grad=None):
        scale = self.under_way[group].scale
        back, good = backward(self, group, grad)
        calls.append(scale)
        return back, good and (scale < 1 or len(calls) % 5 != 0)

    monkeypatch.setattr(Relay, "forward", full)
    monkeypatch.setattr(Relay, "backward", too_large)
    team = await begin(macs, layers)
    assert await train(team, range(6)) == same(macs, alone, 6)
    assert any(scale < 1 for scale in calls)


@in_a_loop
async def test_a_batch_that_fails_leaves_what_came_before(macs, alone):
    macs = macs(2)
    team = await begin(macs)
    await train(team, range(5))
    await team.batch(batch(5, 12), False)
    wrong = batch(7).model_copy(update={"loss_fn": "ppo"})
    with pytest.raises(APIError, match="logprobs"):
        await team.batch(wrong, False)
    await team.batch(batch(55, 5), False)
    await team.optim_step(ADAM)
    same(macs, alone, 6)


@pytest.mark.parametrize("then", [[(0, 2), (2, 6)], [WHOLE]], ids=["split", "whole"])
@pytest.mark.parametrize("first", [[(0, 4), (3, 6)], [WHOLE] * 2], ids=["split", "whole"])
@in_a_loop
async def test_a_saved_state_goes_on_with_another_team(macs, alone, tmp_path, first, then):
    before, after = macs(2), macs(len(then))
    team = await begin(before, first)
    await train(team, range(3))
    on = await team.save("weights", "a")
    assert team.has(on)
    await team.fetch_state(on, tmp_path / "state")
    assert not list(tmp_path.glob("state.*"))

    hands = [m.hand(held) for m, held in zip(after, then, strict=True)]
    other = Team(hands)
    paths = await other.send_state(tmp_path / "state")
    await other.from_state(paths, True)
    await other.forget(paths)
    await train(other, range(3, 6))
    same(after, alone, 6)
