"""Session semantics: LoRA setup, loss math, gradient accumulation, optimizer step."""

import math

import pytest
import torch
from peft.utils import get_peft_model_state_dict

from postlab import _types as types
from postlab.engine import session
from postlab.engine.errors import APIError
from postlab.engine.session import Session, cross_entropy_sum, make_batch

from .conftest import datum, tiny_factory

REQ = types.CreateSessionRequest(base_model="unsloth/tiny-bnb-4bit", rank=4, seed=1)


def new_session(**overrides) -> Session:
    tie = overrides.pop("tie_word_embeddings", True)
    return Session.create("s_test", REQ.model_copy(update=overrides), tiny_factory(tie))


def nudge(s: Session) -> None:
    """Moves lora_B off zero, so lora_A gets gradients too."""
    s.load_adapter_weights({k: v + 0.05 for k, v in s.adapter_weights().items()})


def test_cross_entropy_sum_hand_computed():
    logits = torch.tensor([[[0.0, 0.0], [math.log(3.0), 0.0]]])  # p = [.5,.5], [.75,.25]
    targets = torch.tensor([[0, 1]])
    weights = torch.tensor([[1.0, 2.0]])
    loss, lp = cross_entropy_sum(logits, targets, weights)
    assert loss.item() == pytest.approx(-math.log(0.5) - 2 * math.log(0.25), rel=1e-6)
    assert lp[0].tolist() == pytest.approx([math.log(0.5), math.log(0.25)], rel=1e-6)


def test_lora_layers_and_model_info():
    s = new_session()
    info = s.model_info
    assert (info["rank"], info["scale"], info["unembed_lora"]) == (4, 20.0, False)
    # 2 blocks x (q,k,v,o + gate,up,down) = 14 LoRA layers
    names = list(s.adapter_weights())
    assert len(names) == 14 * 2 and all("lora_" in n for n in names)


def test_train_attn_only_and_unembed():
    s = new_session(train_mlp=False, tie_word_embeddings=False)
    names = list(s.adapter_weights())
    assert not any(".mlp." in n for n in names)
    assert any(".lm_head." in n for n in names)
    assert s.model_info["unembed_lora"] is True


def test_lora_alpha_sets_the_scale_and_nothing_else():
    ours, tinkers = new_session(), new_session(lora_alpha=32)
    assert (ours.model_info["scale"], tinkers.model_info["scale"]) == (20.0, 8.0)  # 32 / rank 4
    assert tinkers.adapter_config()["lora_alpha"] == 32
    same = ours.adapter_weights()
    assert all(torch.equal(v, same[k]) for k, v in tinkers.adapter_weights().items())


def test_starting_weights_depend_only_on_the_seed_and_the_layers_name():
    everything = new_session(tie_word_embeddings=False).adapter_weights()
    for left_out in ({"train_mlp": False}, {"train_attn": False}, {"train_unembed": False}):
        some = new_session(tie_word_embeddings=False, **left_out).adapter_weights()
        assert 0 < len(some) < len(everything)
        assert all(torch.equal(v, everything[k]) for k, v in some.items())
    a = [v for k, v in everything.items() if "lora_A" in k and "q_proj" in k]
    assert len(a) == 2 and not torch.equal(*a)  # each layer has its own
    other = new_session(tie_word_embeddings=False, seed=2).adapter_weights()
    assert not any(torch.equal(v, other[k]) for k, v in everything.items() if "lora_A" in k)
    assert all(not v.any() for k, v in everything.items() if "lora_B" in k)


def test_starting_weights_are_spread_as_pefts_are():
    """PEFT draws lora_A evenly between ±1/sqrt(inputs)."""
    for name, v in new_session().adapter_weights().items():
        if "lora_A" in name:
            limit = v.shape[1] ** -0.5
            assert v.abs().max() <= limit
            assert v.std().item() == pytest.approx(limit / 3**0.5, rel=0.25)


def test_without_a_seed_two_sessions_start_differently():
    a, b = (new_session(seed=None).adapter_weights() for _ in range(2))
    assert not any(torch.equal(v, b[k]) for k, v in a.items() if "lora_A" in k)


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
    nudge(s)
    s.forward_backward(batch4[:2])
    s.forward_backward(batch4[2:])
    accumulated = s.grads
    s.grads = None
    s.forward_backward(batch4)
    combined = s.grads
    a, b = (torch.cat([g.flatten() for g in grads]) for grads in (accumulated, combined))
    assert (a - b).norm() < 2e-5 * b.norm()  # float32 rounding; in float64 it's 4e-16
    assert any(g.abs().max() > 0 for k, g in zip(s.params, combined, strict=True) if "lora_A" in k)


def test_loss_matches_transformers_own_loss():
    s = new_session()
    nudge(s)
    full = [[1, 5, 9, 13, 17, 21], [2, 6, 10, 14]]
    prompts = [2, 1]
    ours = s.forward_backward([datum(t, p) for t, p in zip(full, prompts, strict=True)])
    total_w = sum(len(t) - p for t, p in zip(full, prompts, strict=True))
    ids = torch.tensor([full[0], full[1] + [0, 0]])
    labels = torch.tensor([[-100] * 2 + full[0][2:], [-100] + full[1][1:] + [-100] * 2])
    ref = s.model(input_ids=ids, labels=labels).loss  # the mean over the labelled tokens
    assert ours.metrics["loss:sum"] / total_w == pytest.approx(ref.item(), abs=1e-5)


def test_a_failed_call_leaves_the_gradient_buffer_alone(batch4, monkeypatch):
    s = new_session()
    s.forward_backward(batch4[:2])
    before = [g.clone() for g in s.grads]

    def out_of_memory(*_):
        raise RuntimeError("MPS backend out of memory")

    with monkeypatch.context() as m:
        m.setattr(torch.autograd, "grad", out_of_memory)
        with pytest.raises(RuntimeError):
            s.forward_backward(batch4[2:])
    assert all(torch.equal(a, b) for a, b in zip(before, s.grads, strict=True))
    assert s.tokens_seen == sum(d.model_input.length for d in batch4[:2])


def in_float16(s: Session, change=lambda g: g) -> None:
    """Gradients pass through float16 on their way back, as they do in a Mac's 4-bit layers."""
    layer = s.model.get_decoder().layers[1]
    back = lambda g: change(g.to(torch.float16)).to(g.dtype)  # noqa: E731
    layer.mlp.register_forward_hook(lambda _module, _args, out: out.register_hook(back) and None)


def test_a_gradient_too_big_for_float16_is_computed_again_scaled_down(batch4):
    big = [d.model_copy(deep=True) for d in batch4]
    for d in big:
        d.loss_fn_inputs["weights"].data = [w * 1e7 for w in d.loss_fn_inputs["weights"].data]
    exact, s = new_session(), new_session()
    nudge(exact), nudge(s)
    in_float16(s)
    want, got = exact.forward_backward(big), s.forward_backward(big)
    assert got.metrics == want.metrics
    a, b = (torch.cat([g.flatten() for g in x.grads]) for x in (s, exact))
    assert (a - b).norm() < 1e-2 * b.norm()  # 65504 is float16's limit; it was NaN
    assert s.tokens_seen == exact.tokens_seen  # counted once


def test_broken_numbers_are_an_error_and_change_nothing(batch4):
    s = new_session()
    s.forward_backward(batch4[:2])
    before = [g.clone() for g in s.grads]
    in_float16(s, lambda g: g * math.nan)
    with pytest.raises(APIError) as e:
        s.forward_backward(batch4[2:])
    assert (e.value.status, e.value.code) == (422, "not_finite")
    assert all(torch.equal(a, b) for a, b in zip(before, s.grads, strict=True))


def test_a_loss_that_is_not_a_number_is_an_error(batch4):
    s = new_session()
    s.load_adapter_weights({k: v * math.nan for k, v in s.adapter_weights().items()})
    for call in (s.forward, s.forward_backward):
        with pytest.raises(APIError) as e:
            call(batch4)
        assert e.value.code == "not_finite" and "learning rate" in e.value.message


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


def test_only_lora_trains_and_names_match_pefts(batch4):
    s = new_session(tie_word_embeddings=False)
    base = {k: v.clone() for k, v in s.model.state_dict().items() if "lora_" not in k}
    s.forward_backward(batch4)
    s.optim_step(types.AdamParams(learning_rate=1e-2))
    after = s.model.state_dict()
    assert all(torch.equal(v, after[k]) for k, v in base.items())
    theirs = get_peft_model_state_dict(s.model, save_embedding_layers=False)
    assert s.adapter_weights().keys() == theirs.keys()
    assert all(torch.equal(v, theirs[k]) for k, v in s.adapter_weights().items())


def kept(session, batch):
    """Bytes that training keeps from the forward pass until the backward pass."""
    seen = {}

    def pack(t):
        seen[t.untyped_storage()._cdata] = t.untyped_storage().nbytes()
        return t

    with torch.autograd.graph.saved_tensors_hooks(pack, lambda t: t):
        session.forward_backward(batch)
    return sum(seen.values())


@pytest.mark.parametrize("tied", [True, False])
@pytest.mark.parametrize("room", [None, 0])
def test_saving_memory_changes_no_number(batch4, monkeypatch, tied, room):
    """Scored in pieces, and with layers computed again instead of kept."""
    req = types.CreateSessionRequest(base_model="tiny", rank=4, seed=1)
    usual, lean = (Session.create("s", req, tiny_factory(tied)) for _ in range(2))
    a = usual.forward_backward(batch4)
    monkeypatch.setattr("postlab.engine.session.SCORED_AT_ONCE", 3)
    lean.room = room
    b = lean.forward_backward(batch4)
    assert b.metrics["loss:sum"] == pytest.approx(a.metrics["loss:sum"], abs=1e-5)
    for x, y in zip(a.loss_fn_outputs, b.loss_fn_outputs, strict=True):
        assert y["logprobs"].data == pytest.approx(x["logprobs"].data, abs=1e-5)
    for x, y in zip(usual.grads, lean.grads, strict=True):
        torch.testing.assert_close(x, y, atol=2e-5, rtol=1e-4)
    assert not lean.model.training


def test_only_whole_pieces_are_scored(batch4, monkeypatch):
    """PyTorch 2.16 on Metal gives NaN gradients for some pieces of 10 to 15 tokens."""
    s = Session.create("s", types.CreateSessionRequest(base_model="tiny", rank=4), tiny_factory())
    sizes, score = [], session.checkpoint

    def then(work, hidden, targets, **kw):
        sizes.append(len(targets))
        return score(work, hidden, targets, **kw)

    monkeypatch.setattr(session, "checkpoint", then)
    s.forward_backward(batch4)
    assert set(sizes) == {session.SCORED_AT_ONCE}


def test_without_room_layers_are_not_kept(batch4):
    req = types.CreateSessionRequest(base_model="tiny", rank=4, seed=1)
    usual, lean = (Session.create("s", req, tiny_factory()) for _ in range(2))
    lean.room = 0
    assert kept(lean, batch4) < kept(usual, batch4) / 2


def test_a_model_we_do_not_know_is_scored_its_own_way(batch4):
    """Some models change their scores after the last layer."""
    s = Session.create("s", types.CreateSessionRequest(base_model="tiny", rank=4), tiny_factory())
    s.model.config.model_type = "something"
    called = []
    s.model.register_forward_hook(lambda *_: called.append(1))
    assert s.forward(batch4).metrics["loss:sum"] > 0 and called


def test_tokens_at_once_grow_with_the_room():
    s = Session.create("s", types.CreateSessionRequest(base_model="tiny", rank=4), tiny_factory())
    s.room = None
    assert s.tokens_at_once() == 2048
    s.room = 0
    assert s.tokens_at_once() == 256
    s.room = 5 * 2**20
    assert 256 < s.tokens_at_once() < 2048
