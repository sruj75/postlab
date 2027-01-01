"""An ordinary Tinker script trains through the gateway, with the same numbers as without it."""

import asyncio

import httpx
import pytest
import tinker

from postlab import _types as types
from postlab import models
from postlab.network.place import Place

from ..conftest import KEY, serve_engine
from ..engine.conftest import datum
from .conftest import BASE, TOKEN

ROWS = [([1, 5, 9, 13, 17, 21], 2), ([2, 6, 10, 14], 1), ([3, 7, 11, 15, 19, 23, 27, 31], 3)]


def theirs(tokens, n_prompt):
    ours = datum(tokens, n_prompt)
    inputs = {k: v.to_numpy() for k, v in ours.loss_fn_inputs.items()}
    return tinker.Datum(model_input=tinker.ModelInput.from_ints(tokens[:-1]), loss_fn_inputs=inputs)


async def on_the_engine(url):
    """The same training without the gateway."""
    place = Place(url, KEY)
    req = types.CreateSessionRequest(base_model=BASE, rank=4, seed=7, lora_alpha=32)
    sid = (await place.create(req)).session_id
    losses = []
    for _ in range(20):
        ask = types.ForwardBackwardRequest(
            data=[datum(*row) for row in ROWS], loss_fn="cross_entropy"
        )
        path, step = f"/v1/sessions/{sid}/forward_backward", types.OptimStepRequest()
        out = await place._send("POST", path, types.ForwardBackwardOutput, ask)
        step.adam_params.learning_rate = 1e-2
        await place.optim(sid, step)
        losses.append(out.metrics["loss:sum"])
    await place.close()
    return losses


def test_twenty_steps_give_the_same_losses_as_the_engine(gateway, tmp_path):
    with serve_engine(tmp_path / "direct") as url:
        direct = asyncio.run(on_the_engine(url))
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=7).result()
    losses = []
    for _ in range(20):
        out = tc.forward_backward([theirs(*row) for row in ROWS], "cross_entropy")
        tc.optim_step(tinker.AdamParams(learning_rate=1e-2)).result()
        losses.append(out.result().metrics["loss:sum"])
    assert losses == pytest.approx(direct, abs=1e-6)
    assert losses[-1] < losses[0] / 2


def test_checks_between_steps_change_nothing_in_the_training(gateway):
    batch, others = [theirs(*ROWS[0])], [theirs(*row) for row in ROWS[1:]]
    found = []
    for checks in (0, 2):
        with gateway.client() as client:
            tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=7).result()
            for _ in range(6):
                for _ in range(checks):
                    tc.forward(others, "cross_entropy").result()
                learned = tc.forward_backward(batch, "cross_entropy")
                tc.optim_step(tinker.AdamParams(learning_rate=1e-2)).result()
            found.append(learned.result().metrics["loss:sum"])
    assert found[0] == found[1]


def test_calls_sent_without_waiting_run_in_order(gateway):
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    batch = [theirs(*row) for row in ROWS]
    futures = []
    for _ in range(8):
        futures.append(tc.forward_backward(batch, "cross_entropy"))
        tc.optim_step(tinker.AdamParams(learning_rate=1e-2))
    held = tc.forward(batch, "cross_entropy")
    losses = [f.result().metrics["loss:sum"] for f in futures] + [held.result().metrics["loss:sum"]]
    assert losses == sorted(losses, reverse=True)
    logprobs = futures[0].result().loss_fn_outputs[1]["logprobs"].tolist()
    assert len(logprobs) == 3 and all(x < 0 for x in logprobs)


def test_info(gateway):
    client = gateway.client()
    tc = client.create_lora_training_client(base_model=BASE, rank=4).result()
    info = tc.get_info()
    assert info.model_data.model_name == BASE and info.lora_rank == 4 and info.is_lora
    fits = client.get_server_capabilities().supported_models
    assert [m.model_name for m in fits] == [
        "Qwen/Qwen2.5-0.5B-Instruct",
        "Qwen/Qwen3-0.6B",
        "meta-llama/Llama-3.2-1B-Instruct",
    ]


@pytest.mark.parametrize(
    "headers, status",
    [
        ({}, 401),
        ({"X-API-Key": "tml-wrong"}, 401),
        ({"X-API-Key": TOKEN, "Host": "evil.example"}, 403),
        ({"X-API-Key": TOKEN, "Origin": "https://evil.example"}, 403),
        ({"X-API-Key": TOKEN, "Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-API-Key": TOKEN}, 200),
    ],
)
def test_who_may_call(gateway, headers, status):
    r = httpx.get(f"{gateway.url}/api/v1/healthz", headers=headers)
    assert r.status_code == status, r.text


def test_a_call_that_arrives_twice_counts_once(gateway):
    """The SDK sends a call again when it saw no answer, with the same number."""
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    h = {"X-API-Key": TOKEN}
    batch = [theirs(*row) for row in ROWS]
    first = tc.forward_backward(batch, "cross_entropy").result().metrics["loss:sum"]
    body = {"model_id": tc.model_id, "seq_id": 99, "adam_params": {"learning_rate": 1e-2}}
    ids = [
        httpx.post(f"{gateway.url}/api/v1/optim_step", json=body, headers=h).json()["request_id"]
        for _ in range(2)
    ]
    assert ids[0] == ids[1]
    after = tc.forward_backward(batch, "cross_entropy").result().metrics["loss:sum"]
    assert after < first  # a second step without gradients would have failed the run


def test_a_refused_call_says_why_and_the_run_goes_on(gateway):
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    batch = [theirs(*row) for row in ROWS]
    with pytest.raises(tinker.BadRequestError, match="PostLab doesn't support images or sound yet"):
        picture = tinker.types.ImageChunk(data=b"", format="png")
        inputs = {**batch[0].loss_fn_inputs}
        seen = tinker.Datum(model_input=tinker.ModelInput(chunks=[picture]), loss_fn_inputs=inputs)
        tc.forward_backward([seen], "cross_entropy").result()
    long = [batch[0], theirs(list(range(60)) * 40, 1)]
    with pytest.raises(tinker.RequestFailedError, match="Example 2 is 2,399 tokens long"):
        tc.forward_backward(long, "cross_entropy").result()
    assert tc.forward_backward(batch, "cross_entropy").result().metrics["loss:sum"] > 0


def test_an_example_may_be_as_long_as_every_mac_has_room_for(gateway, monkeypatch):
    monkeypatch.setattr(models, "longest", lambda *_: 2560)
    monkeypatch.setattr(models, "need_gb", lambda *_: 1.0)
    client = gateway.client()
    listed = client.get_server_capabilities().supported_models
    assert {m.max_context_length for m in listed} == {2560}
    tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    fits, too_long = ([theirs(list(range(60)) * n, 1)] for n in (40, 50))
    found = tc.forward_backward(fits, "cross_entropy").result()
    assert len(found.loss_fn_outputs[0]["logprobs"].data) == 2399
    with pytest.raises(tinker.RequestFailedError, match="2,999 tokens long.*up to 2,560"):
        tc.forward_backward(too_long, "cross_entropy").result()


def test_a_failure_on_the_mac_reaches_the_script(gateway):
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4).result()
    with pytest.raises(tinker.RequestFailedError, match="no gradients"):
        tc.optim_step(tinker.AdamParams()).result()


def test_our_own_mistakes_end_at_once(gateway, monkeypatch):
    """The SDK would try a 500 again for minutes."""
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4).result()
    monkeypatch.setattr(gateway.runs, "later", lambda *_: 1 / 0)
    with pytest.raises(tinker.BadRequestError, match="inside PostLab .ZeroDivisionError"):
        tc.optim_step(tinker.AdamParams()).result()
