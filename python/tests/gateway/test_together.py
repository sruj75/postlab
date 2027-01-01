"""Runs find Macs to train with by themselves (SPEC-shared-batches), and models that fit no Mac are
shared out (SPEC-split-model): the SDK, a gateway and several real engines."""

import time

import pytest
import tinker

from postlab import models
from postlab.engine.part import Relay
from postlab.network import sharing
from postlab.network.place import Facts, Place
from postlab.network.plan import Plan
from postlab.network.sharing import Candidate, could_hold, split
from postlab.network.team import Hand, Team

from ..conftest import SLOW
from .conftest import BASE, until
from .test_helpers import Many, ask
from .test_saving import trainer
from .test_training import ROWS, theirs

ADAM = tinker.AdamParams(learning_rate=1e-3)
BATCH = [theirs(*row) for row in ROWS * 8]


@pytest.fixture
def slow(monkeypatch):
    """Training takes long enough for help, and longer with more examples."""
    monkeypatch.setattr("postlab.network.helping.LOOK_EVERY_S", 0.05)
    monkeypatch.setattr("postlab.network.helping.NO_HELP_FOR_S", 0.5)
    monkeypatch.setattr("postlab.network.plan.LATENCY_S", 0.001)
    forward = Relay.forward

    def slowly(self, group, layers, data, *how):
        time.sleep(0.01 * len(data))
        return forward(self, group, layers, data, *how)

    monkeypatch.setattr(Relay, "forward", slowly)


@pytest.fixture
def many(tmp_path, quickly, slow):
    made = []

    def make(count):
        made.append(Many(tmp_path, count))
        return made[-1]

    yield make
    for one in made:
        one.close()


def train(client, steps, batch=BATCH):
    losses = []
    for _ in range(steps):
        losses.append(client.forward_backward(batch, "cross_entropy"))
        client.optim_step(ADAM).result()
    return [one.result().metrics["loss:sum"] for one in losses]


def hands(macs):
    return sorted(hand.id for hand in macs.runs.active.computer.team.hands)


def train_until(client, what, batch=BATCH):
    """Macs join and leave between two steps."""
    losses = []
    until(lambda: losses.extend(train(client, 1, batch)) or what(), 60)
    return losses


def test_idle_macs_join_and_the_result_stays_the_same(many, gateway):
    macs, batch = many(3), BATCH * 3  # on a slow computer, sharing less wouldn't pay
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 3, batch)
    losses += train(client, 3, batch)
    said = macs.progress("trained")[-1]
    assert said["step"] == len(losses) and len({mac["name"] for mac in said["macs"]}) == 3
    assert sum(mac["share"] for mac in said["macs"]) == pytest.approx(1, abs=1e-3)
    assert all(mac["seconds"] > 0 and mac["bytes_per_s"] for mac in said["macs"][1:])
    # Which is less depends on how busy this computer is: test_every_kind has a clock of its own.
    assert said["alone_s"] > 0 and said["seconds"] > 0 and "of_layers" not in said
    alone = trainer(gateway)
    assert losses == pytest.approx(train(alone, len(losses), batch), rel=1e-6)
    assert macs.helping() == [1, 2]
    macs.stop_run()
    until(lambda: macs.busy() == [])


def test_a_small_batch_is_not_worth_it(many, monkeypatch):
    monkeypatch.setattr("postlab.network.plan.LATENCY_S", 0.1)
    macs = many(2)
    train(trainer(macs), 6, BATCH[:3])
    time.sleep(0.2)
    assert macs.busy() == [0]
    (said,) = macs.progress("trained")  # once, though its numbers change with every step
    assert (
        said["why"].startswith("A second Mac wouldn't help: a step takes 0.") and said["step"] > 1
    )


def test_the_planner_is_not_asked_the_same_again(many, monkeypatch):
    """It holds up the whole gateway while it thinks, and that's long with many Macs."""
    asked, plan = [], sharing.plan
    monkeypatch.setattr(sharing, "plan", lambda *about: asked.append(about) or plan(*about))
    macs = many(1)
    train(trainer(macs), 2)
    time.sleep(0.2)
    before = len(asked)
    time.sleep(0.5)  # it looks for help 10 times
    assert before and len(asked) == before


def test_the_runs_own_mac_leaves_and_another_one_is_it_now(many, gateway):
    macs = many(3)
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 3)
    macs.may_help = set()
    path = client.save_state("here").result().path
    sampler = client.save_weights_and_get_sampling_client()
    whole = ask(sampler, 2, 2)
    macs.leave(0)
    losses += train(client, 2)
    assert hands(macs) == ["mac-1", "mac-2"]
    until(lambda: macs.progress("moved"))
    (moved,) = macs.progress("moved")
    assert moved["again"] == 0 and moved["step"] in (len(losses) - 2, len(losses) - 1)
    assert macs.runs.active.computer.macs == ["mac-1"] and macs.helping() == [2]
    assert ask(sampler, 2, 2) == whole
    alone = trainer(gateway)
    assert losses == pytest.approx(train(alone, len(losses)), abs=1e-4)
    assert macs.runs.saved[path].there


def test_a_run_that_waits_for_a_mac_gets_one_that_helps(many):
    macs = many(2)
    client = trainer(macs)
    train_until(client, lambda: len(hands(macs)) == 2)
    first = macs.runs.active
    other = trainer(macs)  # there's no idle one
    train(client, 2)
    train(other, 1)
    assert [h.id for h in first.computer.team.hands] == ["mac-0"]
    assert macs.runs.active.computer.macs == ["mac-1"] and macs.helping() == []


def test_one_that_makes_it_slower_is_let_go(many, monkeypatch):
    macs = many(2)
    client = trainer(macs)
    train_until(client, lambda: len(hands(macs)) == 2)
    monkeypatch.setattr("postlab.network.plan.LATENCY_S", 5.0)
    train(client, sharing.STRIKES)
    assert hands(macs) == ["mac-0"]
    until(lambda: macs.busy() == [0])


def test_macs_that_train_write_answers_too(many, monkeypatch):
    monkeypatch.setattr("postlab.network.helping.HELP_FROM_S", 60)  # none comes only for that
    macs = many(3)
    client = trainer(macs)
    train_until(client, lambda: len(hands(macs)) == 3)
    sent = []
    send = Place.send_state

    async def seen(self, folder):
        sent.append(self.id)
        return await send(self, folder)

    monkeypatch.setattr(Place, "send_state", seen)
    for _ in range(3):
        ask(client.save_weights_and_get_sampling_client(), 32, 4, 4)
        train(client, 1)
    assert sum(n > 0 for n in macs.wrote()) == 3
    assert not sent  # each has the weights already


class Small(Many):
    """The model fits none of the Macs."""

    async def find(self, need, only, said_no):
        (hand,) = await super().find(need, only, said_no)
        free = [i for i in sorted(self.online) if self.engines[i].engine.session is None]
        assert only is None and int(hand.id[-1]) in free
        return [Hand(self.place(free[0]), (0, 1)), Hand(self.place(free[1]), (1, 2))]


def test_more_macs_join_a_split_model(tmp_path, quickly, slow, gateway, monkeypatch):
    # Whether it's worth it is for test_plan: with two layers it's a close call.
    parts = {"mac-0": (0, 1), "mac-1": (1, 2)}
    monkeypatch.setattr(
        sharing, "plan", lambda macs, *_: Plan({m.id: parts.get(m.id, (0, 2)) for m in macs})
    )
    macs = Small(tmp_path, 3)
    try:
        client = trainer(macs)
        losses = train_until(client, lambda: len(hands(macs)) == 3)
        losses += train(client, 3)
        said = macs.progress("trained")[-1]
        assert [mac["layers"] for mac in said["macs"]][:2] == [[0, 1], [1, 2]]
        assert macs.helping() == [2] and len(macs.runs.active.computer.macs) == 2
        assert losses == pytest.approx(train(trainer(gateway), len(losses)), abs=1e-4)
        macs.leave(0)  # the third has its layers too, so the run goes on
        losses += train(client, 2)
        assert not macs.progress("resumed") and "mac-0" not in macs.runs.active.computer.macs
    finally:
        macs.close()


def test_a_mac_moves_to_the_layers_where_it_is_of_more_use(
    tmp_path, quickly, slow, gateway, monkeypatch
):
    """The first Mac is fast, so a helper takes the last layers too. Then the first gets slow."""
    forward, macs, more_s = Relay.forward, Small(tmp_path, 3), [0.0, 0.015 * SLOW, 0.015 * SLOW]

    def slower(self, group, layers, data, *how):
        for engine, more in zip(macs.engines, more_s, strict=True):
            if self.session is engine.engine.session:
                time.sleep(more * len(data))
        return forward(self, group, layers, data, *how)

    monkeypatch.setattr(Relay, "forward", slower)
    monkeypatch.setattr(sharing, "MOVE_EVERY_S", 0.0)
    # On a busy computer one look can be wrong. The next has to come before the test is over.
    monkeypatch.setattr("postlab.network.helping.TOO_SOON_S", 0.5)
    monkeypatch.setattr(
        models, "shape_of", lambda name: models.Shape(2, 1.0, 0.1, True, 8, 16, 512)
    )
    find = macs.helper

    def one_layer(*about):
        place = find(*about)
        if place is not None:
            place.facts.room_gb = 2.5
        return place

    macs.network.helper = one_layer

    def helps_with(layers, *who):
        return any(h.layers == layers and h.id in who for h in macs.runs.active.computer.team.hands)

    try:
        client = trainer(macs)
        losses = train_until(client, lambda: helps_with((1, 2), "mac-2"))
        more_s[0] = 0.06 * SLOW
        losses += train_until(client, lambda: helps_with((0, 1), "mac-1", "mac-2"))
        assert not any(e["again"] for e in macs.progress("moved"))  # the run went on meanwhile
        losses += train(client, 2)
        assert losses == pytest.approx(train(trainer(gateway), len(losses)), abs=1e-4)
    finally:
        macs.close()


def test_a_split_model_trains_saves_moves_and_goes_on(tmp_path, quickly, slow, gateway):
    macs, alone = Small(tmp_path, 4), trainer(gateway)
    macs.may_help = set()
    try:
        client = trainer(macs)
        losses = train(client, 2)
        path = client.save_state("two").result().path
        losses += train(client, 1)
        macs.leave(1)
        losses += train(client, 2)
        assert (
            len(macs.runs.active.computer.macs) == 2
            and "mac-1" not in macs.runs.active.computer.macs
        )
        assert len(macs.progress("moved")) == 1
        said = macs.progress("trained")[-1]
        assert [mac["layers"] for mac in said["macs"]] == [[0, 1], [1, 2]]
        assert said["of_layers"] == 2 and said["seconds"] > 0 and "alone_s" not in said
        with pytest.raises(tinker.RequestFailedError, match="split over several Macs"):
            ask(client.save_weights_and_get_sampling_client(), 1, 1)
        client.save_weights_for_sampler("final").result()
        expected = train(alone, 5)
        assert losses == pytest.approx(expected, abs=1e-4)
        macs.stop_run()
        until(lambda: not macs.runs.going)
        assert macs.progress("adapter")
        service = macs.client()
        again = service.create_training_client_from_state_with_optimizer(path).result()
        assert train(again, 2) == pytest.approx(expected[2:4], abs=1e-4)
    finally:
        macs.close()


def test_which_macs_could_hold_a_big_model():
    big = "Qwen/Qwen3-14B"
    assert not could_hold(big, 32, [5.3]).holds
    assert len(could_hold(big, 32, [5.3, 10.6]).holds) == 2
    assert len(could_hold(big, 32, [5.3, 5.3, 5.3, 5.3]).holds) >= 3
    why = could_hold("Qwen/Qwen3-32B", 32, [5.3, 5.3])
    assert not why.holds and "together" in why.why
    assert "can't share" in could_hold(BASE, 32, [5.3]).why
    for name, shape in models.SHAPES.items():
        ends = 1 if shape.tied else 2
        size = shape.layers * shape.layer_gb + ends * shape.words_gb
        assert size * 1.5 + 0.5 == pytest.approx(models.need_gb(name), abs=0.06)


def test_a_faster_mac_gets_more_layers():
    import asyncio

    class Timed(Place):
        def __init__(self, name, speed):
            super().__init__("http://127.0.0.1:1", "", name, name, Facts(room_gb=12.0))
            self.speed = speed

        async def measure(self):
            return self.speed

        async def hold(self, _ticket):
            pass

    async def go():
        macs = [Candidate(Timed("slow", 2e4)), Candidate(Timed("fast", 6e4))]
        return await split("Qwen/Qwen3-14B", 32, macs)

    layers = {hand.id: hand.layers[1] - hand.layers[0] for hand in asyncio.run(go())}
    assert sum(layers.values()) == 40 and layers["fast"] >= 2 * layers["slow"]


@pytest.mark.parametrize(
    "facts, chosen",
    [
        ({}, "b"),  # so each of these facts has to change something
        ({"b": {"link": 2e5}}, "a"),
        ({"b": {"join_s": 900.0}}, "a"),  # it has to download the model first
        ({"b": {"stays": 0.1}, "a": {"stays": 0.9}}, "a"),
        ({"b": {"helped": 30.0}, "a": {"helped": 2.0}}, "a"),
    ],
)
def test_what_is_known_of_a_mac_decides_who_shares_a_model(facts, chosen, monkeypatch):
    """Two are enough: c, which has the most room, and one of the others. All are equally fast."""
    monkeypatch.setattr("postlab.network.plan.SOONER", 0.3)

    class Same(Place):
        async def measure(self):
            return 6e4

        async def hold(self, _ticket):
            pass

    async def go():
        def mac(name, room_gb):
            about = Facts(room_gb=room_gb, **facts.get(name, {}))
            return Candidate(Same("http://127.0.0.1:1", "", name, name, about))

        return await split("Qwen/Qwen3-14B", 32, [mac("a", 9.0), mac("b", 9.0), mac("c", 14.0)])

    import asyncio

    assert {hand.id for hand in asyncio.run(go())} == {chosen, "c"}


def test_a_mac_with_room_for_some_of_the_layers_helps_one_that_has_them_all(
    many, gateway, monkeypatch
):
    monkeypatch.setattr(
        models, "shape_of", lambda name: models.Shape(2, 1.0, 0.1, True, 8, 16, 512)
    )
    forward = Relay.forward

    def slowly(self, group, layers, data, *how):
        time.sleep(0.02 * len(data) * (layers[1] - layers[0]))
        return forward(self, group, layers, data, *how)

    monkeypatch.setattr(Relay, "forward", slowly)
    macs = many(2)
    find = macs.helper

    def small(need, part):
        assert part  # it's asked for Macs that hold only a part of the model too
        place = find(need, part)
        if place is not None:
            place.facts.room_gb = 2.5  # for one of the two layers
        return place

    macs.network.helper = small
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 2)
    path = client.save_state("here").result().path
    losses += train(client, 3)
    said = macs.progress("trained")[-1]
    # The first has them all, and leaves one of the two to the other while they train.
    assert sorted(mac["layers"] for mac in said["macs"]) == [[0, 1], [1, 2]]
    assert said["of_layers"] == 2 and said["alone_s"] and said["seconds"]
    alone = trainer(gateway)
    assert losses == pytest.approx(train(alone, len(losses)), abs=1e-4)
    prompt = ask(client.save_weights_and_get_sampling_client(), 2, 2)
    assert len(prompt) == 2  # the first has all layers, so it can write
    again = macs.client().create_training_client_from_state_with_optimizer(path).result()
    assert train(again, 1)


def test_nobody_waits_for_a_mac_with_a_slow_connection(many, monkeypatch):
    look = Team._look

    async def slow_link(self, hand, others):
        await look(self, hand, others)
        hand.link = 1000.0

    monkeypatch.setattr(Team, "_look", slow_link)
    macs = many(2)
    client = trainer(macs)
    met = []
    train_until(client, lambda: macs.runs.active.computer.sharing.no_use())
    met = hands(macs)
    train(client, 2)
    assert met == hands(macs) == ["mac-0"]
    assert all(len(said.get("macs", [])) < 2 for said in macs.progress("trained"))
    assert not macs.progress("moved")


def test_layers_change_hands_and_one_gets_them_all_to_write(many, gateway, monkeypatch):
    macs = many(2)
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 2)
    macs.may_help = set()
    path = client.save_state("before").result().path
    parts = Plan(holds={"mac-0": (0, 1), "mac-1": (1, 2)})
    monkeypatch.setattr(sharing, "plan", lambda *_: parts)
    losses += train_until(client, lambda: not macs.runs.active.computer.team.whole)
    monkeypatch.setattr(sharing, "plan", lambda *_: None)
    losses += train(client, 2)
    assert [mac["layers"] for mac in macs.progress("trained")[-1]["macs"]] == [[0, 1], [1, 2]]
    assert len(ask(client.save_weights_and_get_sampling_client(), 2, 2)) == 2
    assert macs.runs.active.computer.team.whole
    losses += train(client, 2)
    alone = trainer(gateway)
    before = train(alone, len(losses))
    assert losses == pytest.approx(before, abs=1e-4)
    again = macs.client().create_training_client_from_state_with_optimizer(path).result()
    assert train(again, 1)  # its files are on Macs that had other layers then


def test_an_owner_who_is_back_has_their_mac_at_once(many, gateway):
    """First that of a Mac that helps, then that of the run's own."""
    macs = many(3)
    macs.may_help = {1}
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 2)
    for i, moves in ((1, 0), (0, 1)):
        doing = client.forward_backward(BATCH, "cross_entropy")
        time.sleep(0.05)
        began = time.monotonic()
        macs.owner_is_back(i)
        until(lambda i=i: i not in macs.busy(), 3)
        assert time.monotonic() - began < 3  # after the group that it's computing
        client.optim_step(ADAM).result()
        losses.append(doing.result().metrics["loss:sum"])
        losses += train(client, 1)
        assert len(macs.progress("moved")) == moves
    assert macs.busy() == [2]
    alone = trainer(gateway)
    assert losses == pytest.approx(train(alone, len(losses)), abs=1e-4)
