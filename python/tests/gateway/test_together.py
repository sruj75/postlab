"""Runs find Macs to train with by themselves (SPEC-shared-batches), and models that fit no Mac are
shared out (SPEC-split-model): the SDK, a gateway and several real engines."""

import time

import pytest
import tinker

from postlab import models
from postlab.engine.part import Relay
from postlab.gateway import sharing
from postlab.gateway.place import Place
from postlab.gateway.sharing import Candidate, could_hold, split
from postlab.gateway.team import Hand

from .conftest import BASE, until
from .test_helpers import Many, ask
from .test_saving import trainer
from .test_training import ROWS, theirs

ADAM = tinker.AdamParams(learning_rate=1e-3)
BATCH = [theirs(*row) for row in ROWS * 8]


@pytest.fixture
def slow(monkeypatch):
    """Training takes long enough for help, and longer with more examples."""
    monkeypatch.setattr("postlab.gateway.runs.HELP_EVERY_S", 0.05)
    monkeypatch.setattr("postlab.gateway.runs.NO_HELP_FOR_S", 0.5)
    monkeypatch.setattr("postlab.gateway.plan.LATENCY_S", 0.001)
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
    return sorted(hand.id for hand in macs.runs.active.team.hands)


def train_until(client, what):
    """Macs join and leave between two steps."""
    losses = []
    until(lambda: losses.extend(train(client, 1)) or what(), 20)
    return losses


def test_idle_macs_join_and_the_result_stays_the_same(many, gateway):
    macs = many(3)
    client = trainer(macs)
    losses = train_until(client, lambda: len(hands(macs)) == 3)
    losses += train(client, 3)
    said = macs.progress("trained")[-1]
    assert said["step"] == len(losses) and len({mac["name"] for mac in said["macs"]}) == 3
    assert sum(mac["share"] for mac in said["macs"]) == pytest.approx(1, abs=1e-3)
    assert all(mac["seconds"] > 0 and mac["bytes_per_s"] for mac in said["macs"][1:])
    assert said["alone_s"] > said["seconds"] > 0 and "of_layers" not in said
    alone = trainer(gateway)
    assert losses == pytest.approx(train(alone, len(losses)), abs=1e-4)
    assert macs.helping() == [1, 2]
    macs.stop_run()
    until(lambda: macs.busy() == [])


def test_a_small_batch_is_not_worth_it(many, monkeypatch):
    monkeypatch.setattr("postlab.gateway.plan.LATENCY_S", 0.1)
    macs = many(2)
    train(trainer(macs), 6, BATCH[:3])
    time.sleep(0.2)
    assert macs.busy() == [0]
    (said,) = macs.progress("trained")  # once, though its numbers change with every step
    assert (
        said["why"].startswith("A second Mac wouldn't help: a step takes 0.") and said["step"] > 1
    )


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
    assert macs.runs.active.macs == ["mac-1"] and macs.helping() == [2]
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
    assert [h.id for h in first.team.hands] == ["mac-0"]
    assert macs.runs.active.macs == ["mac-1"] and macs.helping() == []


def test_one_that_makes_it_slower_is_let_go(many, monkeypatch):
    macs = many(2)
    client = trainer(macs)
    train_until(client, lambda: len(hands(macs)) == 2)
    monkeypatch.setattr("postlab.gateway.plan.LATENCY_S", 5.0)
    train(client, sharing.STRIKES)
    assert hands(macs) == ["mac-0"]
    until(lambda: macs.busy() == [0])


def test_macs_that_train_write_answers_too(many, monkeypatch):
    monkeypatch.setattr("postlab.gateway.runs.HELP_FROM_S", 60)  # none comes only for that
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

    async def find_place(self, run, only, refused):
        place = await super().find_place(run, only, refused)
        free = [i for i in sorted(self.online) if self.engines[i].engine.session is None]
        assert only is None and int(place.id[-1]) in free
        return [Hand(self.place(free[0]), (0, 1)), Hand(self.place(free[1]), (1, 2))]


def test_a_split_model_trains_saves_moves_and_goes_on(tmp_path, quickly, slow, gateway):
    macs, alone = Small(tmp_path, 4), trainer(gateway)
    try:
        client = trainer(macs)
        losses = train(client, 2)
        path = client.save_state("two").result().path
        losses += train(client, 1)
        macs.leave(1)
        losses += train(client, 2)
        assert len(macs.runs.active.macs) == 2 and "mac-1" not in macs.runs.active.macs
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
            super().__init__("http://127.0.0.1:1", "", name, name)
            self.speed = speed

        async def measure(self):
            return self.speed

    async def go():
        macs = [Candidate(Timed("slow", 2e4), 12.0), Candidate(Timed("fast", 6e4), 12.0)]
        return await split("Qwen/Qwen3-14B", 32, macs)

    layers = {hand.id: hand.layers[1] - hand.layers[0] for hand in asyncio.run(go())}
    assert sum(layers.values()) == 40 and layers["fast"] >= 2 * layers["slow"]
