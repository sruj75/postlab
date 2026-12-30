"""Batches too big for one call go out in groups, and nothing about the result shows it."""

import asyncio
import random

import httpx
import pytest
import tinker
import torch

from postlab import _types as types
from postlab.engine.errors import APIError as EngineError
from postlab.gateway.journal import Journal, Numbers
from postlab.gateway.keep import Keep
from postlab.gateway.place import Place
from postlab.gateway.runs import Run, Script, groups
from postlab.gateway.wire import Refused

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
        self.run.calls = Keep(folder / "moving")

    async def start(self, at_once):
        await self.run.begin(self.place)
        self.run.tokens_at_once = at_once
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
        if request.url.path.endswith("forward_backward"):
            self.calls += 1
            if self.calls % 3 == 0:
                self.lost += 1
                await response.aread()
                raise httpx.ReadError("cut")
        return response


def test_a_cut_connection_counts_no_group_twice(mac, monkeypatch):
    monkeypatch.setattr("postlab.gateway.place.RETRY_BACKOFF_S", (0.01,))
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
    from postlab.engine.session import Session

    real, sizes = Session.forward_backward, []

    def small_gpu(self, data, *how):
        sizes.append(len(data))
        if len(data) > 5:
            raise EngineError(500, "gpu_failed", "The host's GPU gave up.")
        return real(self, data, *how)

    monkeypatch.setattr(Session, "forward_backward", small_gpu)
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
    from postlab.engine.session import Session

    real, calls = Session.forward_backward, []

    def fails_on_the_third(self, data, *how):
        calls.append(1)
        if len(calls) == 3:
            raise EngineError(422, "not_finite", "The numbers got too large.")
        return real(self, data, *how)

    monkeypatch.setattr(Session, "forward_backward", fails_on_the_third)
    m = mac("m")

    async def go():
        run = await m.start(60)
        with pytest.raises(Exception, match="too large"):
            await run.forward_backward(asked(many(20)), False)
        with pytest.raises(Refused, match="last saved state"):
            await run.optim_step(types.AdamParams())
        with pytest.raises(Refused, match="last saved state"):
            await run.forward_backward(asked(many(2)), False)

    asyncio.run(go())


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
