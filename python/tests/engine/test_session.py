"""Session semantics: LoRA setup, loss math, gradient accumulation, optimizer step."""

import math

import mlx.core as mx
import mlx.nn as nn
import numpy as np
import pytest
from mlx.utils import tree_flatten, tree_map
from mlx_lm.tuner.trainer import default_loss

from postlab import types
from postlab.engine.errors import APIError
from postlab.engine.session import Session, cross_entropy_sum, make_batch

from .conftest import datum, tiny_factory

REQ = types.CreateSessionRequest(base_model="mlx-community/tiny", rank=4, seed=1)


def new_session(**overrides) -> Session:
    tie = overrides.pop("tie_word_embeddings", True)
    return Session.create("s_test", REQ.model_copy(update=overrides), tiny_factory(tie))


def test_cross_entropy_sum_hand_computed():
    logits = mx.array([[[0.0, 0.0], [math.log(3.0), 0.0]]])  # p = [.5,.5], [.75,.25]
    targets = mx.array([[0, 1]])
    weights = mx.array([[1.0, 2.0]])
    loss, lp = cross_entropy_sum(logits, targets, weights)
    assert loss.item() == pytest.approx(-math.log(0.5) - 2 * math.log(0.25), rel=1e-6)
    np.testing.assert_allclose(np.array(lp), [[math.log(0.5), math.log(0.25)]], rtol=1e-6)


def test_lora_layers_and_model_info():
    s = new_session()
    info = s.model_info
    assert (info["rank"], info["scale"], info["unembed_lora"]) == (4, 20.0, False)
    # 2 blocks x (q,k,v,o + gate,up,down) = 14 LoRA layers
    names = [k for k, _ in tree_flatten(s.model.trainable_parameters())]
    assert len(names) == 14 * 2 and all("lora_" in n for n in names)


def test_train_attn_only_and_unembed():
    s = new_session(train_mlp=False, tie_word_embeddings=False)
    names = [k for k, _ in tree_flatten(s.model.trainable_parameters())]
    assert not any(".mlp." in n for n in names)
    assert any(n.startswith("lm_head.") for n in names)
    assert s.model_info["unembed_lora"] is True


def test_nothing_selected_is_rejected():
    with pytest.raises(APIError) as e:
        new_session(train_attn=False, train_mlp=False, train_unembed=False)
    assert e.value.code == "invalid_request"


def test_zero_weight_tokens_contribute_nothing():
    s = new_session()
    a = s.forward_backward([datum([1, 2, 3, 4, 5], 2)]).metrics["loss:sum"]
    s.grads = None
    d = datum([1, 2, 3, 4, 5], 2)
    d.loss_fn_inputs["target_tokens"].data[0] = 63  # changes a weight-0 target only
    b = s.forward_backward([d]).metrics["loss:sum"]
    assert a == pytest.approx(b, rel=1e-6)


def test_logprobs_per_datum_have_input_length(batch4):
    out = new_session().forward_backward(batch4)
    assert [o["logprobs"].shape for o in out.loss_fn_outputs] == [[5], [3], [7], [4]]
    assert out.loss_fn_output_type == "ArrayRecord"


def test_accumulated_grads_equal_combined_batch(batch4):
    s = new_session()
    # Nudge lora_b off zero so lora_a gradients are non-trivial too.
    s.model.update(tree_map(lambda p: p + 0.05, s.model.trainable_parameters()))
    s.forward_backward(batch4[:2])
    s.forward_backward(batch4[2:])
    accumulated = dict(tree_flatten(s.grads))
    s.grads = None
    s.forward_backward(batch4)
    combined = dict(tree_flatten(s.grads))
    assert accumulated.keys() == combined.keys()
    for k in combined:
        np.testing.assert_allclose(np.array(accumulated[k]), np.array(combined[k]), atol=1e-5)
    assert any(np.abs(np.array(v)).max() > 0 for k, v in combined.items() if "lora_a" in k)


def test_loss_matches_mlx_lm_default_loss():
    s = new_session()
    s.model.update(tree_map(lambda p: p + 0.05, s.model.trainable_parameters()))
    full = [[1, 5, 9, 13, 17, 21], [2, 6, 10, 14, 0, 0]]
    prompt_lens, lengths = [2, 1], [6, 4]
    data = [datum(t[:n], p) for t, n, p in zip(full, lengths, prompt_lens, strict=True)]
    ours = s.forward_backward(data).metrics["loss:sum"]
    total_w = sum(n - p for n, p in zip(lengths, prompt_lens, strict=True))
    # default_loss masks targets at steps in [offset, length]; offset = prompt_len.
    bounds = [[p, n - 1] for p, n in zip(prompt_lens, lengths, strict=True)]
    ref, ntoks = default_loss(s.model, mx.array(full), mx.array(bounds))
    assert ntoks.item() == total_w
    assert ours / total_w == pytest.approx(ref.item(), abs=1e-5)


def test_optim_step_clears_grads_and_needs_grads(batch4):
    s = new_session()
    with pytest.raises(APIError):
        s.optim_step(types.AdamParams())
    s.forward_backward(batch4)
    s.optim_step(types.AdamParams(grad_clip_norm=1.0))
    assert s.grads is None


def test_twenty_steps_halve_the_loss(batch4):
    s = new_session()
    first = None
    for _ in range(20):
        loss = s.forward_backward(batch4).metrics["loss:sum"]
        first = first if first is not None else loss
        s.optim_step(types.AdamParams(learning_rate=1e-2))
    final = s.forward_backward(batch4).metrics["loss:sum"]
    assert final < 0.5 * first


def test_make_batch_validates_lengths_and_limit():
    d = datum([1, 2, 3, 4], 1)
    d.loss_fn_inputs["weights"].data.append(1.0)
    d.loss_fn_inputs["weights"].shape = None
    with pytest.raises(APIError) as e:
        make_batch([d])
    assert e.value.code == "invalid_request"
    with pytest.raises(APIError) as e:
        make_batch([datum(list(range(1, 12)), 1)], max_seq_len=5)
    assert e.value.code == "too_large"


def test_value_and_grad_is_wrt_lora_only():
    s = new_session()
    grads = nn.value_and_grad(s.model, s._loss)(s.model, make_batch([datum([1, 2, 3], 1)]))[1]
    assert all("lora_" in k for k, _ in tree_flatten(grads))
