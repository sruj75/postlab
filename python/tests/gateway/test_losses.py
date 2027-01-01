"""Tinker's losses, as a script asks for them (SPEC-gateway). What they compute is in the engine's
tests; here it's that everything arrives there and comes back."""

import json

import numpy as np
import pytest
import tinker
import torch

from postlab import _losses
from postlab import _types as types

from ..engine.test_losses import CONFIGS, RL, examples, new_session
from .conftest import BASE

HERE = [loss for loss in RL if loss != "stable_reinforce"]


def theirs(d):
    inputs = {k: v.to_numpy() for k, v in d.loss_fn_inputs.items()}
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(d.model_input.to_ints()), loss_fn_inputs=inputs
    )


@pytest.fixture
def tc(gateway):
    return gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=1).result()


@pytest.mark.parametrize("at_once", [2048, 8])
@pytest.mark.parametrize("loss", HERE)
def test_a_loss_has_the_engines_numbers(tc, gateway, loss, at_once):
    """However many examples fit on the Mac at once."""
    gateway.runs.active.computer.team.hands[0].room = at_once
    direct = new_session(lora_alpha=32)
    data = examples(loss)
    batch = [theirs(d) for d in data]
    for step in range(3):
        ours = direct.forward_backward(data, loss, CONFIGS[loss])
        out = tc.forward_backward(batch, loss, CONFIGS[loss]).result()
        assert out.metrics == pytest.approx(ours.metrics, rel=1e-3, abs=1e-5), step
        for a, b in zip(out.loss_fn_outputs, ours.loss_fn_outputs, strict=True):
            assert np.allclose(a["logprobs"].to_numpy(), b["logprobs"].to_numpy(), atol=1e-4)
        direct.optim_step(types.AdamParams(learning_rate=1e-2))
        tc.optim_step(tinker.AdamParams(learning_rate=1e-2)).result()


def test_the_page_shows_the_loss_per_token_that_was_judged(tc, gateway):
    data = examples("ppo")
    out = tc.forward_backward([theirs(d) for d in data], "ppo").result()
    tc.optim_step(tinker.AdamParams(learning_rate=1e-2)).result()
    judged = sum(a != 0 for d in data for a in d.loss_fn_inputs["advantages"].data)
    (log,) = gateway.jobs.glob("*/progress.jsonl")
    steps = [json.loads(line) for line in log.read_text().splitlines()]
    (loss,) = [e["loss"] for e in steps if e["event"] == "step"]
    assert loss == pytest.approx(out.metrics["loss:sum"] / judged)


@pytest.mark.parametrize("sparse", [False, True])
def test_a_teachers_likely_tokens_as_targets(tc, sparse):
    """As the cookbook distils: 20 tokens at each position, most of them often empty."""
    tokens, weights = torch.zeros(6, 20, dtype=torch.long), torch.zeros(6, 20)
    tokens[3:, :3] = torch.tensor([[7, 8, 9], [10, 11, 12], [13, 14, 15]])
    weights[3:, :3] = torch.tensor([0.7, 0.2, 0.1])
    pack = tinker.TensorData.from_torch_sparse if sparse else tinker.TensorData.from_torch
    d = tinker.Datum(
        model_input=tinker.ModelInput.from_ints([1, 2, 3, 4, 5, 6]),
        loss_fn_inputs={"target_tokens": pack(tokens), "weights": pack(weights)},
    )
    assert (d.loss_fn_inputs["weights"].sparse_crow_indices is not None) == sparse
    out = tc.forward_backward([d], "cross_entropy").result()
    found = out.loss_fn_outputs[0]["logprobs"]
    assert found.shape == [6, 20]
    loss = -(found.to_numpy() * weights.numpy()).sum()
    assert out.metrics["loss:sum"] == pytest.approx(loss, rel=1e-5)


def test_what_a_loss_cannot_use_is_refused_with_the_reason(tc):
    (ppo, *_), (gspo, *_) = examples("ppo"), examples("gspo")

    def refused(d, loss, config=None):
        with pytest.raises(tinker.BadRequestError) as e:
            tc.forward_backward([d], loss, config).result()
        return str(e.value)

    assert "example 1 has no advantages, which ppo needs" in refused(
        theirs(ppo.model_copy(update={"loss_fn_inputs": _without(ppo, "advantages")})), "ppo"
    )
    assert "has sequence_ratio_mask, which cispo doesn't use" in refused(theirs(gspo), "cispo")
    assert "dro needs a beta" in refused(theirs(ppo), "dro")
    assert "ppo has no setting 'clip'" in refused(theirs(ppo), "ppo", {"clip": 0.2})
    assert set(_losses.KINDS) >= set(HERE)
    assert tc.forward_backward([theirs(ppo)], "ppo").result().metrics  # and the run goes on


def _without(d, name):
    return {k: v for k, v in d.loss_fn_inputs.items() if k != name}
