"""Every kind of training (SPEC-network) on one Mac and on eight that aren't equally fast: the same
result, and nobody told PostLab which kind it is."""

import math
import statistics
import time

import pytest
import tinker
import torch

from postlab.engine import sampling
from postlab.engine.guards import IS_MAC
from postlab.engine.part import Relay
from postlab.network.ways import FORWARD

from .test_helpers import Many
from .test_saving import trainer
from .test_training import ROWS, theirs

ADAM = tinker.AdamParams(learning_rate=1e-3)
# Seconds that each needs for an example. Nearly all that they do has to be that: they share one
# computer, and GitHub's are slower.
PACE = [s * (1 if IS_MAC else 2) for s in (0.10, 0.12, 0.20, 0.08, 0.15, 0.10, 0.25, 0.12)]
CHATS = [theirs(*row) for row in ROWS * 16]
STEPS = 8


@pytest.fixture
def eight(tmp_path, quickly, monkeypatch):
    monkeypatch.setattr("postlab.network.helping.LOOK_EVERY_S", 0.05)
    monkeypatch.setattr("postlab.network.helping.HELP_FROM_S", 0.2)
    monkeypatch.setattr("postlab.network.plan.LATENCY_S", 0.001)
    macs, forward, pick = Many(tmp_path, 8), Relay.forward, sampling.Choice.pick

    def trains(self, group, layers, data, *how):
        *_, forward_only = how
        for engine, pace in zip(macs.engines, PACE, strict=True):
            if engine.engine.session is self.session:
                time.sleep(pace * len(data) * (FORWARD if forward_only else 1))
        return forward(self, group, layers, data, *how)

    def writes(self, logprobs, numbers):
        time.sleep(0.001 * len(logprobs))
        return pick(self, logprobs, numbers)

    monkeypatch.setattr(Relay, "forward", trains)
    monkeypatch.setattr(sampling.Choice, "pick", writes)
    yield macs
    macs.close()


def learn(client, data, loss="cross_entropy", **kw):
    out = client.forward_backward(data, loss, **kw)
    client.optim_step(ADAM).result()
    return out.result().metrics


def chat(client, _step):
    return learn(client, CHATS)["loss:sum"]


def preferences(client, _step):
    """Of each two examples the first one is better."""

    def dpo(data, logprobs):
        weights = [d.loss_fn_inputs["weights"].to_torch() for d in data]
        sums = torch.stack([(lp * w).sum() for lp, w in zip(logprobs, weights, strict=True)])
        loss = -torch.nn.functional.logsigmoid(0.1 * (sums[0::2] - sums[1::2])).sum()
        return loss, {"loss": loss.item()}

    out = client.forward_backward_custom(CHATS, dpo)
    client.optim_step(ADAM).result()
    return out.result().metrics["loss"]


def never_seen(client, _step):
    """Scores first, then learns most from what it was the least sure of."""
    scores = client.forward(CHATS, "cross_entropy").result().loss_fn_outputs
    data = []
    for one, said in zip(CHATS, scores, strict=True):
        sure = statistics.fmean(said["logprobs"].to_torch().exp().tolist())
        weights = one.loss_fn_inputs["weights"].to_torch() * (1 - sure)
        inputs = {**one.loss_fn_inputs, "weights": tinker.TensorData.from_torch(weights)}
        data.append(tinker.Datum(model_input=one.model_input, loss_fn_inputs=inputs))
    return learn(client, data)["loss:sum"]


def answers(client, step, prompts, tokens=6, tool_s=0.0):
    """It writes, gets a reward from this Mac, and learns by it."""
    sampler, data, total = client.save_weights_and_get_sampling_client(), [], 0.0
    asked = []
    for i, prompt in enumerate(prompts):
        params = tinker.SamplingParams(max_tokens=tokens, seed=100 * step + i, stop=[])
        asked.append((prompt, sampler.sample(tinker.ModelInput.from_ints(prompt), 8, params)))
    for prompt, future in asked:
        for said in future.result().sequences:
            time.sleep(tool_s)
            reward = sum(token % 2 for token in said.tokens) / len(said.tokens)
            total += reward
            text, before = [*prompt, *said.tokens], len(prompt) - 1
            inputs = {
                "target_tokens": text[1:],
                "logprobs": [0.0] * before + list(said.logprobs),
                "advantages": [0.0] * before + [reward - 0.5] * len(said.tokens),
            }
            ints = tinker.ModelInput.from_ints(text[:-1])
            data.append(tinker.Datum(model_input=ints, loss_fn_inputs=inputs))
    learn(client, data, "ppo")
    return total


def reward(client, step):
    return answers(client, step, [[1, 2, i] for i in range(12)])


def slow_tool(client, step):
    """Two turns, and between them a tool on this Mac."""
    sampler = client.save_weights_and_get_sampling_client()
    params = tinker.SamplingParams(max_tokens=3, seed=step, stop=[])
    first = [sampler.sample(tinker.ModelInput.from_ints([1, 2, i]), 1, params) for i in range(12)]
    prompts = [[1, 2, i, *f.result().sequences[0].tokens, 9] for i, f in enumerate(first)]
    return answers(client, step, prompts, tool_s=0.002)


@pytest.mark.parametrize("kind", [chat, preferences, never_seen, reward, slow_tool])
def test_the_same_on_one_mac_and_on_eight(eight, gateway, kind):
    client, alone = trainer(eight), trainer(gateway)
    got = [kind(client, step) for step in range(STEPS)]
    steps = [t for t in eight.progress("trained") if t.get("macs")]
    assert got == pytest.approx([kind(alone, step) for step in range(STEPS)], abs=1e-3)
    assert not math.isnan(got[-1])
    last = steps[-1]
    if kind is chat:  # what the page says about one Mac is what it really took
        assert last["alone_s"] == pytest.approx(len(CHATS) * PACE[0], rel=0.1)
    assert last["step"] == STEPS and len(last["macs"]) > 3
    assert last["alone_s"] > 1.7 * last["seconds"]
    if kind is slow_tool:  # it learned from few examples, which can't be divided evenly
        return
    # SPEC-network: 10 points, on Macs of their own. Here all eight and the test are one process.
    busy = [mac["seconds"] / last["seconds"] for mac in last["macs"]]
    # GitHub's computers do other people's work too, so they're less even.
    even, half = (0.4, 0.4) if IS_MAC else (0.5, 0.3)
    assert max(busy) - min(busy) < even and min(busy) > half
    off = [abs(t["seconds"] / t["expected_s"] - 1) for t in steps[-2:]]
    assert min(off) < (0.25 if IS_MAC else 0.5)
