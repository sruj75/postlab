"""A model whose layers are in several sessions: the numbers of the whole one (SPEC-split-model)."""

import math

import pytest
import torch

from postlab import _types as types
from postlab.engine.errors import APIError
from postlab.engine.part import Relay
from postlab.engine.session import Session, layer_of

from .conftest import tiny_factory
from .test_losses import CONFIGS, RL, examples

COUNT = 8
REQ = types.CreateSessionRequest(base_model="unsloth/tiny-bnb-4bit", rank=4, seed=1)
WAYS = {
    "in 2": [(0, 4), (4, 8)],
    "in 3": [(0, 1), (1, 6), (6, 8)],
    "in 5": [(0, 2), (2, 3), (3, 4), (4, 7), (7, 8)],
    "in 8": [(i, i + 1) for i in range(8)],
} | {f"at {i}": [(0, i), (i, 8)] for i in range(1, 8)}


def session(layers=None, tied=True, **overrides) -> Session:
    req = REQ.model_copy(update={"layers": layers, **overrides})
    return Session.create("s_test", req, tiny_factory(tied, COUNT))


def nudge(*sessions: Session) -> None:
    """Moves lora_B off zero, so lora_A gets gradients too."""
    for s in sessions:
        s.load_adapter_weights({k: v + 0.05 for k, v in s.adapter_weights().items()})


def through(relays, ways, data, group="g", scale=1.0, **how):
    """One group, forward and back. Returns what the last one says, and whether all were good."""
    came = None
    for relay, layers in zip(relays, ways, strict=True):
        came = relay.forward(group, layers, data, came, scale=scale, **how)
    grad, good = None, []
    for relay in reversed(relays):
        grad, fine = relay.backward(group, grad)
        good.append(fine)
    for relay in relays:
        relay.settle(group, all(good))
    return came, all(good)


def grads_of(*sessions) -> dict[str, torch.Tensor]:
    return {k: g for s in sessions for k, g in zip(s.params, s.grads, strict=True) if g is not None}


def assert_same(mine, whole, within=1e-5):
    assert mine.keys() == whole.keys()
    biggest = max(g.abs().max() for g in whole.values())
    assert max((mine[k] - whole[k]).abs().max() for k in whole) <= within * biggest


@pytest.mark.parametrize("ways", WAYS.values(), ids=WAYS.keys())
@pytest.mark.parametrize("tied", [True, False], ids=["tied", "untied"])
def test_the_gradients_of_the_whole_model(batch4, ways, tied):
    whole, some = session(tied=tied), [session(layers, tied) for layers in ways]
    nudge(whole, *some)
    assert [n for s in some for n in s.params if layer_of(n) is not None] == [
        n for n in whole.params if layer_of(n) is not None
    ]
    relays = [Relay(s) for s in some]
    for data in (batch4[:2], batch4[2:]):
        out, good = through(relays, ways, data)
        right = whole.forward_backward(data)
        assert good and out.metrics["loss:sum"] == pytest.approx(right.metrics["loss:sum"], 1e-6)
        for a, b in zip(out.loss_fn_outputs, right.loss_fn_outputs, strict=True):
            assert a["logprobs"].data == pytest.approx(b["logprobs"].data, abs=1e-5)
    assert_same(grads_of(*some), grads_of(whole))


def test_groups_go_different_ways_through_macs_that_share_layers(batch4):
    """Two Macs with overlapping layers and one with all of them."""
    whole, a, b, c = session(), session((0, 5)), session((3, 8)), session()
    nudge(whole, a, b, c)
    a, b, c = Relay(a), Relay(b), Relay(c)
    through([a, b], [(0, 3), (3, 8)], batch4[:1], "1")
    through([a, b], [(0, 5), (5, 8)], batch4[1:2], "2")
    through([a, c], [(0, 4), (4, 8)], batch4[2:3], "3")
    through([c], [(0, 8)], batch4[3:], "4")
    whole.forward_backward(batch4)
    total = {}
    for relay in (a, b, c):
        for k, g in grads_of(relay.session).items():
            total[k] = total[k] + g if k in total else g
    assert_same(total, grads_of(whole))


def test_groups_under_way_at_once_come_back_in_any_order(batch4):
    ways = [(0, 3), (3, 8)]
    whole, some = session(), [session(w) for w in ways]
    nudge(whole, *some)
    a, b = map(Relay, some)
    for i, one in enumerate(batch4):
        b.forward(str(i), ways[1], [one], a.forward(str(i), ways[0], [one]))
    for i in (2, 0, 3, 1):
        back, _ = b.backward(str(i))
        a.backward(str(i), back)
        a.settle(str(i), True), b.settle(str(i), True)
    whole.forward_backward(batch4)
    assert_same(grads_of(*some), grads_of(whole))


@pytest.mark.parametrize("loss", RL)
def test_every_loss_goes_through_parts(loss):
    ways, data = [(0, 5), (5, 8)], examples(loss)
    whole, some = session(), [session(w) for w in ways]
    nudge(whole, *some)
    out, _ = through([Relay(s) for s in some], ways, data, loss_fn=loss, settings=CONFIGS[loss])
    right = whole.forward_backward(data, loss, CONFIGS[loss])
    assert out.metrics == pytest.approx(right.metrics, rel=1e-4, abs=1e-6)
    assert_same(grads_of(*some), grads_of(whole))


def test_a_group_that_overflowed_on_one_mac_counts_on_none(batch4):
    ways = [(0, 4), (4, 8)]
    whole, some = session(), [session(w) for w in ways]
    nudge(whole, *some)
    a, b = map(Relay, some)
    came = a.forward("g", ways[0], batch4)
    b.forward("g", ways[1], batch4, came)
    back, fine = b.backward("g")
    _, good = a.backward("g", back * math.inf)  # what a number too large for float16 becomes
    assert (fine, good) == (True, False)
    a.settle("g", False), b.settle("g", False)
    assert a.session.grads is None and b.session.grads is None
    # Again, by both, scaled down.
    assert through([a, b], ways, batch4, scale=2.0**-6)[1]
    whole.forward_backward(batch4)
    assert_same(grads_of(*some), grads_of(whole))


def test_only_looking_changes_nothing(batch4):
    a, b = Relay(session((0, 4))), Relay(session((4, 8)))
    came = a.forward("g", (0, 4), batch4, forward_only=True)
    out = b.forward("g", (4, 8), batch4, came, forward_only=True)
    right = session().forward(batch4)
    assert out.metrics["loss:sum"] == pytest.approx(right.metrics["loss:sum"], rel=1e-6)
    assert not (a.under_way or b.under_way or a.session.grads or b.session.grads)


def test_the_step_is_forgotten_whole(batch4):
    a = Relay(session((0, 4)))
    a.forward("1", (0, 4), batch4)
    a.waiting["2"] = [0], [torch.ones(1)]
    a.session.add([0], [torch.ones(1)])
    a.forget()
    assert not a.under_way and not a.waiting and a.session.grads is None


@pytest.mark.parametrize("layers", [(0, 9), (3, 3), (5, 2)])
def test_layers_that_are_not_there_are_refused(layers):
    with pytest.raises(APIError, match="has no layers"):
        session(layers)


def test_layers_of_another_mac_are_refused(batch4):
    a = Relay(session((2, 4)))
    with pytest.raises(APIError, match="has no layers 0-4"):
        a.forward("g", (0, 4), batch4)
    with pytest.raises(APIError, match="No group g"):
        a.backward("g")
    with pytest.raises(APIError, match="Only the first layers"):
        a.forward("g", (2, 4), batch4)
    with pytest.raises(APIError, match="isn't of these"):
        a.forward("g", (2, 4), batch4, torch.zeros(1, 2, 32))
