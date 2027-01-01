"""Batches too big for one call go out in groups, and nothing about the result shows it."""

import asyncio
import random

import httpx
import pytest
import tinker
import torch

from postlab import _types as types
from postlab.engine.errors import APIError as EngineError
from postlab.engine.part import Relay
from postlab.network.batches import groups
from postlab.network.place import Place
from postlab.network.team import Hand, Team
from postlab.runs.journal import Journal, Numbers
from postlab.runs.run import Run
from postlab.runs.script import Script

from ..conftest import KEY, EngineServer
from ..engine.conftest import datum
from .conftest import BASE
from .test_training import ROWS, theirs


def many(n, seed=0):
    rng = random.Random(seed)
    return [datum([rng.randrange(1, 60) for _ in range(rng.randrange(4, 24))], 2) for _ in range(n)]


def asked(data):
    return types.ForwardBackwardRequest(data=data, loss_fn="cross_entropy")


def difference(a, b):
    """Of all gradients together, compared to their size."""
    a, b = (torch.cat([t.flatten().double().cpu() for t in x]) for x in (a, b))
    return ((a - b).norm() / a.norm()).item()


def test_groups_hold_everything_once_and_stay_in_the_budget():
    lengths = [5, 90, 7, 40, 41, 3, 200, 6]
    found = groups(lengths, 100)
    assert sorted(i for g in found for i in g) == list(range(8))
    assert all(len(g) == 1 or len(g) * max(lengths[i] for i in g) <= 100 for g in found)
    assert [6] in found  # longer than the budget: alone
    assert len(found) == 4
    assert groups([9, 3, 5], 27) == [[0, 1, 2]]  # it fits: as it came


class Mac:
    """An engine whose session starts the same every time, and a run on it."""

    def __init__(self, folder, transport=None):
        self.server = EngineServer(folder)
        self.place = Place(self.server.url, KEY)
        if transport is not None:
            self.place._http = httpx.AsyncClient(
                base_url=self.server.url,
                headers=self.place._http.headers,
                transport=transport,
            )
        self.run = Run(Script("s", None, {}), 0, BASE, {"rank": 4, "seed": 3})
        self.run.journal = Journal(folder / "jobs", lambda **_: None)
        self.run.numbers = Numbers(self.run.journal)
        self.run.computer.start(folder / "moving", None)

    async def start(self, at_once):
        self.run.computer.team = team = Team([Hand(self.place)])
        await self.run.computer.moving.begin(team)
        team.hands[0].room = at_once
        return self.run

    @property
    def grads(self):
        return self.server.engine.session.grads

    def stop(self):
        self.server.stop()


@pytest.fixture
def mac(tmp_path):
    macs = []

    def make(name, transport=None):
        macs.append(Mac(tmp_path / name, transport))
        return macs[-1]

    yield make
    for m in macs:
        m.stop()


def test_128_examples_give_the_gradients_of_one_batch(mac):
    batch = many(128)
    whole, cut = mac("whole"), mac("cut")

    async def go():
        a = await (await whole.start(10**6)).forward_backward(asked(batch), False)
        b = await (await cut.start(100)).forward_backward(asked(batch), False)
        return a, b

    a, b = asyncio.run(go())
    assert a.metrics["loss:sum"] == pytest.approx(b.metrics["loss:sum"], rel=1e-6)
    for x, y in zip(a.loss_fn_outputs, b.loss_fn_outputs, strict=True):  # in the order given
        assert y["logprobs"].data == pytest.approx(x["logprobs"].data, abs=1e-5)
    assert difference(whole.grads, cut.grads) < 1e-5


class Cut(httpx.AsyncHTTPTransport):
    """The Mac does the work, but every third answer is lost on the way back."""

    calls = lost = 0

    async def handle_async_request(self, request):
        response = await super().handle_async_request(request)
        if request.url.path.endswith("/part"):
            self.calls += 1
            if self.calls % 3 == 0:
                self.lost += 1
                await response.aread()
                raise httpx.ReadError("cut")
        return response


def test_a_cut_connection_counts_no_group_twice(mac, monkeypatch):
    monkeypatch.setattr("postlab.network.place.RETRY_BACKOFF_S", (0.01,))
    batch = many(40)
    transport = Cut()
    whole, cut = mac("whole"), mac("cut", transport)

    async def go():
        await (await whole.start(10**6)).forward_backward(asked(batch), False)
        await (await cut.start(100)).forward_backward(asked(batch), False)

    asyncio.run(go())
    assert transport.lost > 1
    assert difference(whole.grads, cut.grads) < 1e-5


def test_a_full_gpu_gets_smaller_groups(mac, monkeypatch):
    real, sizes = Relay.forward, []

    def small_gpu(self, group, layers, data, *how):
        sizes.append(len(data))
        if len(data) > 5:
            raise EngineError(500, "gpu_failed", "The host's GPU gave up.")
        return real(self, group, layers, data, *how)

    monkeypatch.setattr(Relay, "forward", small_gpu)
    m = mac("m")

    async def go():
        run = await m.start(10**6)
        out = await run.forward_backward(asked(many(32)), False)
        first = len(sizes)
        await run.forward_backward(asked(many(32)), False)
        return out, first

    out, first = asyncio.run(go())
    assert len(out.loss_fn_outputs) == 32
    assert len(sizes) - first < first  # it remembers
    assert max(sizes[first:]) < 32


def test_half_a_batch_is_never_trained_on(mac, monkeypatch):
    real, calls = Relay.forward, []

    def fails_on_the_third(self, *how):
        calls.append(1)
        if len(calls) == 5:
            raise EngineError(422, "invalid_request", "No.")
        return real(self, *how)

    whole, m = mac("whole"), mac("m")

    async def go():
        other = await whole.start(60)
        for batch in (many(8), many(9, seed=2)):
            await other.forward_backward(asked(batch), False)
        run = await m.start(60)
        monkeypatch.setattr(Relay, "forward", fails_on_the_third)
        await run.forward_backward(asked(many(8)), False)
        assert len(calls) < 5
        with pytest.raises(Exception, match="No"):
            await run.forward_backward(asked(many(20)), False)
        # What came before that batch counts, and nothing of the batch itself.
        await run.forward_backward(asked(many(9, seed=2)), False)

    asyncio.run(go())
    assert difference(whole.grads, m.grads) < 1e-5


def test_a_custom_loss_gives_the_gradients_of_plain_autograd(gateway):
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    batch = [theirs(*row) for row in ROWS]
    for d in batch:
        del d.loss_fn_inputs["weights"]

    def squared(_data, logprobs):
        loss = sum((lp**2).sum() for lp in logprobs)
        return loss, {"mine:sum": loss.item()}

    out = tc.forward_backward_custom(batch, squared).result()
    assert out.metrics["mine:sum"] > 0
    session = gateway.engine.engine.session
    found = [g.clone() for g in session.grads]

    ours = [datum(*row) for row in ROWS]
    expected = [torch.zeros_like(g) for g in found]
    for d in ours:
        ids = torch.tensor([d.model_input.to_ints()], device=session.model.device)
        targets = torch.tensor(d.loss_fn_inputs["target_tokens"].data, device=ids.device)
        lp = session.model(input_ids=ids).logits[0].float().log_softmax(-1)
        loss = (lp.gather(1, targets[:, None]) ** 2).sum()
        grads = torch.autograd.grad(loss, list(session.params.values()))
        expected = [e + g for e, g in zip(expected, grads, strict=True)]
    assert difference(expected, found) < 1e-5
    assert isinstance(out, tinker.ForwardBackwardOutput)


@pytest.mark.parametrize("wide", [False, True])
def test_a_loss_made_with_create_custom_loss_gives_the_same_gradients(gateway, wide):
    """The SDK works it out on this Mac, one input per example at a time. ``wide``: several target
    tokens at each position, as when learning from a teacher."""
    client = gateway.client()
    tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    batch = []
    for d in (theirs(*row) for row in ROWS):
        targets = d.loss_fn_inputs["target_tokens"].to_torch()
        if wide:
            targets = torch.stack([targets, (targets + 1) % 30, (targets + 2) % 30], dim=1)
        hopes = torch.linspace(-1, 1, targets.numel()).reshape(targets.shape)
        inputs = {"target_tokens": targets, "hopes": hopes}
        inputs = {name: tinker.TensorData.from_torch(t) for name, t in inputs.items()}
        batch.append(tinker.Datum(model_input=d.model_input, loss_fn_inputs=inputs))

    def near(logprobs, hopes):
        loss = ((logprobs.exp() - hopes) ** 2).sum()
        return loss, {"custom/far:mean": loss}

    def by_hand(data, logprobs):
        pairs = zip(logprobs, (d.loss_fn_inputs["hopes"].to_torch() for d in data), strict=True)
        losses = [near(lp, hopes)[0] for lp, hopes in pairs]
        return sum(losses), {"custom/far:mean": sum(losses).item() / len(losses)}

    rank = 2 if wide else 1
    made = client.create_custom_loss(near, {"logprobs": rank, "hopes": rank}).result()
    session, found = gateway.engine.engine.session, []
    for loss in (by_hand, made):
        out = tc.forward_backward_custom(batch, loss).result()
        found.append((out.metrics, [g.clone() for g in session.grads]))
        tc.optim_step(tinker.AdamParams(learning_rate=0.0)).result()  # and it starts from zero
    (metrics, grads), (same_metrics, same_grads) = found
    assert same_metrics == pytest.approx(metrics, rel=1e-6) and metrics["custom/far:mean"] > 0
    assert difference(grads, same_grads) < 1e-6
