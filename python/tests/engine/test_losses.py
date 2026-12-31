"""Every loss against its published formula, written out here token by token in float64
(https://tinker-docs.thinkingmachines.ai/tinker/losses/)."""

import json
import math
from base64 import b64decode, b64encode
from pathlib import Path

import numpy as np
import pytest
import torch

from postlab import _losses
from postlab import _types as types
from postlab.engine import losses, session
from postlab.engine.errors import APIError
from postlab.engine.session import Batch, make_batch

from .conftest import VOCAB
from .test_session import new_session, nudge

OPENRL = Path(__file__).parent / "fixtures" / "openrl_stable_reinforce.json"

# What a model says now about three texts, and what it said when they were written.
NOW = [[-0.7, -2.0, -0.1], [-1.5, -0.3], [-3.0, -0.2, -0.9, -4.0]]
THEN = [[-0.9, -1.2, -0.1], [-1.5, -1.3], [-1.0, -0.5, -0.9, -2.0]]
ADVANTAGES = [[1.0, -2.0, 0.0], [0.5, 1.5], [-1.0, 0.0, 2.0, 0.7]]
MASK = [[0, 1, 1], [1, 1], [0, 1, 0, 1]]


def clip(x, low, high):
    return min(max(x, low), high)


def by_hand(loss, now, then, advantages, mask, **s):
    """(the loss of one text, its gradient for each of ``now``)."""
    total, grads = 0.0, []
    if loss == "gspo":
        inside = [p - q for p, q, m in zip(now, then, mask, strict=True) if m]
        answer = math.exp(sum(inside) / len(inside))
    for p, q, a in zip(now, then, advantages, strict=True):
        r = math.exp(p - q) if loss != "gspo" else answer
        if loss == "importance_sampling":
            total, grad = total - r * a, -r * a
        elif loss == "dro":
            total -= p * a - 0.5 * s["beta"] * (p - q) ** 2
            grad = -(a - s["beta"] * (p - q))
        elif loss == "cispo":
            c = clip(r, s["low"], s["high"])
            total, grad = total - c * p * a, -c * a
        else:  # ppo, gspo
            c = clip(r, s["low"], s["high"])
            total -= min(r * a, c * a)
            grad = -r * a if r * a <= c * a else 0.0
        grads.append(grad)
    return total, grads


def as_batch(more):
    n = max(map(len, NOW))

    def pad(rows):
        whole = [[*map(float, r), *[0.0] * (n - len(r))] for r in rows]
        return torch.tensor(whole, dtype=torch.float64)

    given = {"logprobs": THEN, "advantages": ADVANTAGES, "sequence_ratio_mask": MASK}
    return (
        pad(NOW).requires_grad_(),
        Batch(
            inputs=None,
            targets=None,
            weights=None,
            lengths=[len(r) for r in NOW],
            real=pad([[1] * len(r) for r in NOW]),
            more={name: pad(rows) for name, rows in {**given, **more}.items()},
        ),
    )


@pytest.mark.parametrize(
    ("loss", "config", "used"),
    [
        ("importance_sampling", {}, {}),
        ("ppo", {}, {"low": 0.8, "high": 1.2}),
        ("ppo", {"clip_low_threshold": 0.9, "clip_high_threshold": 1.1}, {"low": 0.9, "high": 1.1}),
        ("cispo", {}, {"low": 0.0, "high": 4.0}),
        ("cispo", {"clip_high_threshold": 1.5}, {"low": 0.0, "high": 1.5}),
        ("dro", {"beta": 0.05}, {"beta": 0.05}),
        ("dro", {"beta": 2.0}, {"beta": 2.0}),
        ("gspo", {}, {"low": 1 - 3e-4, "high": 1 + 4e-4}),
        ("gspo", {"clip_low_threshold": 0.1, "clip_high_threshold": 9.0}, {"low": 0.1, "high": 9}),
    ],
)
def test_each_loss_and_its_gradient_as_published(loss, config, used):
    now, batch = as_batch({})
    value, metrics = losses.compute(loss, now, None, batch, _losses.settings_of(loss, config))
    (grads,) = torch.autograd.grad(value, now)
    expected = [
        by_hand(loss, *row, **used) for row in zip(NOW, THEN, ADVANTAGES, MASK, strict=True)
    ]
    assert value.item() == pytest.approx(sum(total for total, _ in expected), rel=1e-12)
    for row, (_, wanted) in zip(grads.tolist(), expected, strict=True):
        assert row[: len(wanted)] == pytest.approx(wanted, rel=1e-12, abs=1e-15)
        assert not any(row[len(wanted) :])  # what only fills up
    if loss == "gspo":
        answers = [
            np.mean([p - q for p, q, m in zip(*row, strict=True) if m])
            for row in zip(NOW, THEN, MASK, strict=True)
        ]
        outside = [not used["low"] <= math.exp(a) <= used["high"] for a in answers]
        assert metrics == {
            "gspo_sequence_log_ratio:mean": pytest.approx(np.mean(answers)),
            "gspo_clipped_fraction:mean": pytest.approx(np.mean(outside)),
        }
    else:
        assert metrics == {}


def test_a_token_without_an_advantage_counts_for_nothing_however_unlikely_it_was():
    # Written with a probability of about 0: the ratio alone would be infinite.
    now, batch = as_batch({"logprobs": [[-0.9, -1.2, -2000.0], *THEN[1:]]})
    for loss in ("importance_sampling", "ppo", "cispo"):
        value, _ = losses.compute(loss, now, None, batch, _losses.settings_of(loss, {}))
        (grads,) = torch.autograd.grad(value, now)
        assert value.isfinite() and grads.isfinite().all() and grads[0, 2] == 0


def centered(advantages, config, sampled=None, written=None):
    """(loss, gradient for the scores of all tokens) of the text in OpenRL's fixture."""
    case = json.loads(OPENRL.read_text())
    logits = torch.tensor(case["logits"], dtype=torch.float64, requires_grad=True)
    lp = logits.log_softmax(-1)
    n = len(case["tokens"])
    of = lambda x: torch.tensor([x], dtype=torch.float64)  # noqa: E731
    batch = Batch(None, None, None, [n], None)
    batch.more = {
        "advantages": of(advantages or case["advantages"]),
        "logprobs": of(written or case["written"]),
        "top_logprobs": of(case["top_logprobs"]),
        "sampled": of(sampled or [1.0] * n),
    }
    tokens, top = torch.tensor(case["tokens"]), torch.tensor(case["top_tokens"])
    settings = _losses.settings_of("stable_reinforce", config)
    now = lp.gather(1, tokens[:, None])[:, 0]
    loss, _ = losses.compute(
        "stable_reinforce", now[None], lp.gather(1, top)[None], batch, settings
    )
    return case, now, loss.item(), torch.autograd.grad(loss, logits)[0]


def test_stable_reinforce_has_openrls_numbers():
    case, _, loss, grads = centered(None, {"kl_coeff": 0.0})
    assert loss == pytest.approx(case["loss"], rel=1e-12)
    assert torch.allclose(grads, torch.tensor(case["gradient"], dtype=torch.float64), atol=1e-12)


def test_stable_reinforce_is_centered():
    """The same advantage for every token there could have been moves nothing: averaged over what
    the model wrote, the gradient is 0. The likely tokens are recorded one by one here."""
    then = torch.tensor([[0.6, 0.3, 0.1]], dtype=torch.float64)
    logits = torch.tensor([[0.2, -0.4, 1.0]], dtype=torch.float64, requires_grad=True)
    total = 0
    for token in range(3):
        lp = logits.log_softmax(-1)
        batch = Batch(None, None, None, [1], None)
        one = torch.ones(1, 1, dtype=torch.float64)
        batch.more = {"advantages": one, "logprobs": one, "sampled": one}
        batch.more["top_logprobs"] = then.log()[None]
        settings = {"kl_coeff": 0.0, "kl_estimator": "k1"}
        loss, _ = losses.compute("stable_reinforce", lp[:, [token]], lp[None], batch, settings)
        total += then[0, token] * torch.autograd.grad(loss, logits)[0]
    assert total.abs().max() < 1e-12


@pytest.mark.parametrize("estimator", ["k1", "k3"])
def test_the_kl_of_stable_reinforce_as_published(estimator):
    sampled = [0.0, 1.0, 1.0, 0.0, 1.0, 1.0]
    case, now, without, _ = centered(None, {"kl_coeff": 0.0}, sampled)
    settings = {"kl_coeff": 0.3, "kl_estimator": estimator}
    _, _, loss, _ = centered(None, settings, sampled)
    logs = [p - q for p, q in zip(now.tolist(), case["written"], strict=True)]
    each = [-x if estimator == "k1" else math.exp(x) - 1 - x for x in logs]
    kl = sum(k for k, s in zip(each, sampled, strict=True) if s)
    assert loss - without == pytest.approx(0.3 * kl, rel=1e-9)
    # With k1, the probabilities a script sends change only the reported value.
    other = [q - 0.5 for q in case["written"]]
    same = torch.equal(
        centered(None, settings, sampled)[3], centered(None, settings, sampled, other)[3]
    )
    assert same == (estimator == "k1")


# With a model


def example(tokens, n_prompt, loss, seed=0):
    rng = np.random.default_rng(seed)
    n = len(tokens) - 1
    answer = np.arange(n) >= n_prompt - 1
    d = types.Datum(
        model_input=types.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={
            "target_tokens": tokens[1:],
            "logprobs": np.where(answer, -rng.uniform(3, 5, n), 0),
            "advantages": np.where(answer, rng.normal(size=n), 0),
        },
    )
    if loss == "gspo":
        d.loss_fn_inputs["sequence_ratio_mask"] = types.TensorData.from_numpy(
            answer.astype("f4"), "float32"
        )
    if loss == "stable_reinforce":
        places = np.flatnonzero(answer).tolist()
        likely = np.log(rng.dirichlet(np.ones(VOCAB), len(places)))
        top = np.argsort(-likely, 1)[:, :8]
        chance = np.take_along_axis(likely, top, 1)
        packed = types.Recorded.pack(top, chance, False, places=places)
        d = d.model_copy(update={"recorded": packed})
    return d


def examples(loss):
    texts = [([1, 5, 9, 13, 17, 21], 2), ([2, 6, 10, 14], 1), ([3, 7, 11, 15, 19, 23, 27, 31], 3)]
    return [example(tokens, n, loss, i) for i, (tokens, n) in enumerate(texts)]


CONFIGS = {loss: {"beta": 0.05} if loss == "dro" else None for loss in _losses.KINDS}
RL = [loss for loss in _losses.KINDS if loss != "cross_entropy"]


@pytest.mark.parametrize("loss", RL)
def test_with_a_model_one_by_one_or_together(loss):
    data, config = examples(loss), CONFIGS[loss]
    together, apart = new_session(), new_session()
    for s in (together, apart):
        nudge(s)
    whole = together.forward_backward(data, loss, config)
    parts = [apart.forward_backward([d], loss, config) for d in data]
    found = [p.metrics["loss:sum"] for p in parts]
    assert whole.metrics["loss:sum"] == pytest.approx(sum(found), rel=1e-4)
    for a, b in zip(together.grads, apart.grads, strict=True):
        assert torch.allclose(a, b, rtol=1e-3, atol=1e-5)
    for a, b in zip(whole.loss_fn_outputs, parts, strict=True):
        assert np.allclose(a["logprobs"].data, b.loss_fn_outputs[0]["logprobs"].data, atol=1e-5)
    # And without gradients.
    again = together.forward(data, loss, config)
    assert again.metrics == pytest.approx(whole.metrics, rel=1e-5)
    # What the model said it said is what cross-entropy hears.
    targets = [
        types.Datum(
            model_input=d.model_input,
            loss_fn_inputs={"target_tokens": d.loss_fn_inputs["target_tokens"]},
        )
        for d in data
    ]
    plain = together.forward(targets)
    for a, b in zip(whole.loss_fn_outputs, plain.loss_fn_outputs, strict=True):
        assert np.allclose(a["logprobs"].data, b["logprobs"].data, atol=1e-5)


@pytest.mark.parametrize("loss", RL)
def test_an_answer_with_an_advantage_gets_likelier(loss):
    s, data = new_session(), examples(loss)
    for d in data:
        d.loss_fn_inputs["advantages"].data = [
            float(a != 0) for a in d.loss_fn_inputs["advantages"].data
        ]
        d.loss_fn_inputs["logprobs"].data = (
            s.forward([d], loss, CONFIGS[loss]).loss_fn_outputs[0]["logprobs"].data
        )

    def likely():
        out = s.forward(data, loss, CONFIGS[loss])
        return sum(
            sum(p for p, a in zip(o["logprobs"].data, d.loss_fn_inputs["advantages"].data) if a)  # noqa: B905
            for o, d in zip(out.loss_fn_outputs, data, strict=True)
        )

    before = likely()
    for _ in range(3):
        s.forward_backward(data, loss, CONFIGS[loss])
        s.optim_step(types.AdamParams(learning_rate=1e-2))
    assert likely() > before + 0.1


def test_several_targets_per_token_learn_towards_a_whole_distribution():
    """For distillation: (N, K) targets, with the teacher's probabilities as weights."""
    # With one table for both ends, how far it gets depends on the random numbers it begins with.
    s = new_session(tie_word_embeddings=False)
    d = types.Datum(
        model_input=types.ModelInput.from_ints([1, 2, 3]),
        loss_fn_inputs={
            "target_tokens": np.array([[4, 5], [6, 7], [8, 0]]),
            "weights": np.array([[0.75, 0.25], [0.5, 0.5], [1.0, 0.0]], np.float32),
        },
    )
    out = s.forward([d])
    found = out.loss_fn_outputs[0]["logprobs"]
    assert found.shape == [3, 2]
    weights = d.loss_fn_inputs["weights"].to_numpy()
    assert out.metrics["loss:sum"] == pytest.approx(-(found.to_numpy() * weights).sum(), rel=1e-5)
    at_best = -sum(w * math.log(w) for w in weights.flatten().tolist() if w)
    before = out.metrics["loss:sum"] - at_best
    for _ in range(200):
        s.forward_backward([d])
        s.optim_step(types.AdamParams(learning_rate=2e-2))
    assert s.forward([d]).metrics["loss:sum"] - at_best < 0.25 * before


# Refused, with a reason


@pytest.mark.parametrize(
    ("loss", "config", "why"),
    [
        (
            "cross_entropy",
            {"beta": 1.0},
            "cross_entropy has no setting 'beta'. Its settings: none.",
        ),
        ("ppo", {"clip": 0.2}, "ppo has no setting 'clip'"),
        ("ppo", {"clip_low_threshold": 1.5}, "above clip_high_threshold"),
        ("ppo", {"clip_low_threshold": "0.9"}, "has to be a number"),
        ("cispo", {"clip_high_threshold": math.inf}, "has to be a number"),
        ("dro", None, "dro needs a beta"),
        ("dro", {"beta": -1.0}, "can't be below 0"),
        ("stable_reinforce", {"kl_estimator": "k2"}, '"k1" or "k3"'),
        ("stable_reinforce", {"kl_coeff": -0.1}, "can't be below 0"),
    ],
)
def test_settings_are_checked(loss, config, why):
    with pytest.raises(APIError) as e:
        new_session().forward_backward(examples(loss), loss, config)
    assert e.value.status == 422 and why in e.value.message


def test_inputs_are_checked():
    def refused(d, loss):
        with pytest.raises(APIError) as e:
            make_batch([d], loss=loss)
        return e.value.message

    d = example([1, 2, 3], 1, "ppo")
    assert refused(d, "gspo") == "data[0] has no sequence_ratio_mask, which gspo needs."
    assert refused(d, "cross_entropy") == "data[0] has advantages, which cross_entropy doesn't use."
    assert "no recording" in refused(d, "stable_reinforce")
    d.loss_fn_inputs["advantages"] = types.TensorData.from_numpy(np.zeros(5, np.float32))
    assert "2 tokens, but its advantages" in refused(d, "ppo")
    d = example([1, 2, 3], 1, "gspo")
    d.loss_fn_inputs["sequence_ratio_mask"].data = [0.0, 0.0]
    assert "marks no token" in refused(d, "gspo")


def test_a_recording_that_does_not_fit_is_refused():
    tokens, likely = np.array([[1, 2]]), np.array([[-0.1, -3.0]])
    whole = types.Recorded.pack(tokens, likely, False, places=[1])
    assert [x.tolist() for x in whole.unpack()] == [[[1, 2]], [[pytest.approx(-0.1, 1e-3), -3.0]]]
    d = example([1, 2, 3], 1, "ppo")
    for bad in (
        types.Recorded.pack(tokens, likely, False, places=[2]),
        types.Recorded.pack(tokens, likely, False, places=[-1]),
        types.Recorded.pack(tokens, likely, False, places=[0, 1]),
        # Not rows=2: two places with one token each take as many bytes, so nobody could tell.
        types.Recorded(rows=5, places=[0, 1, 2, 0, 1], packed=whole.packed),
        types.Recorded(rows=1, places=[0], packed=whole.packed[:-8]),
        # Everything is there but the checksum at the end.
        types.Recorded(rows=1, places=[0], packed=b64encode(b64decode(whole.packed)[:-4])),
        types.Recorded.pack(np.array([[1, -2]]), likely, False, places=[1]),
        types.Recorded.pack(np.array([[1, 10**9]]), likely, False, places=[1]),
        types.Recorded(rows=1, places=[0], packed=b"AAAA"),
        types.Recorded.pack(np.ones((1, 500)), np.ones((1, 500)), False, places=[0]),
    ):
        with pytest.raises(APIError) as e:
            new_session().forward([d.model_copy(update={"recorded": bad})], "stable_reinforce")
        assert e.value.status == 422


@pytest.mark.parametrize("bad", [-1, VOCAB])
def test_an_unknown_token_is_refused(bad):
    unread, unmeant = example([1, 2, 3], 1, "ppo"), example([1, 2, 3], 1, "ppo")
    unread.model_input = types.ModelInput.from_ints([1, bad])
    unmeant.loss_fn_inputs["target_tokens"] = types.TensorData.from_numpy(np.array([2, bad]))
    for d in (unread, unmeant):
        with pytest.raises(APIError) as e:
            new_session().forward([d], "ppo")
        assert e.value.status == 422 and "unknown token" in e.value.message


def test_saving_memory_changes_no_loss(monkeypatch):
    data = examples("stable_reinforce")
    a, b = new_session(), new_session()
    whole = a.forward_backward(data, "stable_reinforce")
    monkeypatch.setattr(session, "SCORED_AT_ONCE", 4)
    pieces = b.forward_backward(data, "stable_reinforce")
    assert whole.metrics == pytest.approx(pieces.metrics, rel=1e-5)
    for x, y in zip(a.grads, b.grads, strict=True):
        assert torch.allclose(x, y, rtol=1e-3, atol=1e-6)
