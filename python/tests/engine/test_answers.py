"""Many answers at once are the same as one at a time (SPEC-network)."""

import collections
import math

import numpy as np
import pytest
import torch

from postlab import _types as types
from postlab.engine import sampling
from postlab.engine.errors import APIError
from postlab.engine.sampling import answer

from .conftest import VOCAB, tiny_factory
from .test_sampling import FakeTokenizer
from .test_session import new_session, nudge

PROMPTS = [[1, 5, 9], [2, 6, 10, 14, 18, 22, 26, 30], [3], [1, 5, 9, 13, 17]]


@pytest.fixture(scope="module")
def model():
    return tiny_factory()("x")[0]


def ask(prompt, n=1, **kw):
    fields = {"top", "record", "first", *(f for f in types.Ask.model_fields if "prompt_" in f)}
    more = {k: kw.pop(k) for k in fields & set(kw)}
    params = types.SamplingParams(**{"max_tokens": 12, "temperature": 0.0, **kw})
    return types.Ask(prompt=prompt, num_samples=n, sampling_params=params, **more)


def said(responses):
    return [s.tokens for r in responses for s in r.sequences]


def alone(model, prompt, tokens):
    """The model's log-probabilities of an answer, worked out in one go without a cache."""
    with torch.no_grad():
        logits = model(input_ids=torch.tensor([[*prompt, *tokens]])).logits[0]
    lp = logits.log_softmax(-1)[len(prompt) - 1 : -1]
    return lp, lp[torch.arange(len(tokens)), torch.tensor(tokens)].tolist()


def test_prompts_of_any_length_together_or_one_by_one(model):
    asks = [ask(p, max_tokens=m) for p, m in zip(PROMPTS, (12, 3, 20, 7), strict=True)]
    together = answer(model, None, asks)
    assert said(together) == [t for a in asks for t in said(answer(model, None, [a]))]
    assert [len(t) for t in said(together)] == [12, 3, 20, 7]
    for a, r in zip(asks, together, strict=True):
        (s,) = r.sequences
        assert s.logprobs == pytest.approx(alone(model, a.prompt, s.tokens)[1], abs=1e-4)


def test_an_answer_depends_on_its_seed_and_number_and_nothing_else(model):
    whole = answer(model, None, [ask(PROMPTS[0], 9, temperature=1.0, seed=7)])
    answers = said(whole)
    assert len({tuple(a) for a in answers}) == 9
    # In any group, next to anything else, with any number at once.
    parts = [ask(PROMPTS[0], 2, first=i, temperature=1.0, seed=7) for i in (0, 2, 4, 6)]
    last = ask(PROMPTS[0], 1, first=8, temperature=1.0, seed=7)
    other = [ask(PROMPTS[1], 3, temperature=1.0, seed=8), ask(PROMPTS[2], max_tokens=2)]
    mixed = answer(model, None, [last, *other, *parts])
    assert said([*mixed[3:], mixed[0]]) == answers
    few = answer(model, None, [ask(PROMPTS[0], 9, temperature=1.0, seed=7)], lambda _: 2)
    assert said(few) == answers
    assert [s.sequence_id for s in whole[0].sequences] == [f"q_{i}" for i in range(9)]
    unseeded = [said(answer(model, None, [ask(PROMPTS[0], temperature=1.0)])) for _ in range(2)]
    assert unseeded[0] != unseeded[1]


def test_tokens_come_as_often_as_the_model_says(model):
    n = 4000
    for kw in ({"temperature": 1.0}, {"temperature": 1.7}, {"temperature": 1.0, "top_k": 5}):
        asks = [
            ask(PROMPTS[0], 1000, first=i, max_tokens=1, seed=3, **kw) for i in range(0, n, 1000)
        ]
        count = collections.Counter(t for (t,) in said(answer(model, None, asks)))
        lp = alone(model, PROMPTS[0], [0])[0][0]
        p = (lp / kw["temperature"]).softmax(-1)
        if "top_k" in kw:
            p = torch.where(p >= p.topk(5).values[-1], p, 0)
            p /= p.sum()
        for token in range(VOCAB):
            expected = p[token].item()
            spread = math.sqrt(expected * (1 - expected) / n)
            assert abs(count[token] / n - expected) <= 5 * spread + 1e-9, (kw, token)


def test_answers_that_end_leave_the_others_alone(model):
    free = said(answer(model, None, [ask(p, max_tokens=16) for p in PROMPTS]))
    stops = [free[0][2], free[1][5]]
    asks = [ask(p, max_tokens=16, stop=[s]) for p, s in zip(PROMPTS, stops, strict=False)]
    asks += [ask(p, max_tokens=16) for p in PROMPTS[2:]]
    found = answer(model, None, asks)
    for i in range(2):
        cut = free[i].index(stops[i]) + 1
        assert found[i].sequences[0].tokens == free[i][:cut]
        assert found[i].sequences[0].stop_reason == "stop"
    assert said(found[2:]) == free[2:]


def test_texts_to_stop_at_are_found_over_several_tokens(model):
    ids = FakeTokenizer()
    (free,) = said(answer(model, ids, [ask(PROMPTS[0], max_tokens=16)]))
    text = ids.decode(free[4:7])
    (cut,) = said(answer(model, ids, [ask(PROMPTS[0], max_tokens=16, stop=[text])]))
    assert ids.decode(cut).endswith(text) and text not in ids.decode(cut[:-1])


def test_no_more_at_once_than_fit(model, monkeypatch):
    sizes, real = [], sampling.write
    monkeypatch.setattr(sampling, "write", lambda *a: (sizes.append(len(a[2])), real(*a)))
    seen = []

    def fits(tokens):
        seen.append(tokens)
        return 3

    answer(model, None, [ask(PROMPTS[1], 8, max_tokens=4)], fits)
    assert sizes == [3, 3, 2] and set(seen) == {12}
    sizes.clear()
    answer(model, None, [ask(PROMPTS[2], 100, max_tokens=1)])
    assert sizes == [64, 36]


def test_room_for_answers():
    s = new_session()
    assert s.answers_at_once(1000) > 64
    s.room = 10e6
    fit = s.answers_at_once(100)
    # 2 layers, 2 heads that are kept, 8 numbers each, twice, in 32 bits
    assert fit == int(0.8 * s._room() / (100 * 2 * 2 * 2 * 8 * 4))


def test_a_stop_does_not_wait_for_the_last_token(model):
    left = iter([None] * 5)

    def check(writing):
        assert writing in (0, 4)  # 0 before the first
        if next(left, "over") == "over":
            raise APIError(410, "stopped_by_host", "The host stopped this job.")

    with pytest.raises(APIError, match="stopped"):
        answer(model, None, [ask(PROMPTS[0], 4, max_tokens=1000)], check=check)


def test_the_likeliest_tokens_at_each_written_one(model):
    asks = [ask(PROMPTS[0], 2, temperature=1.0, seed=1, top=5), ask(PROMPTS[1])]
    with_top, without = answer(model, None, asks)
    assert without.sequences[0].top is None
    for s in with_top.sequences:
        tokens, logprobs = s.top.unpack()
        assert tokens.shape == logprobs.shape == (12, 5)
        lp = alone(model, PROMPTS[0], s.tokens)[0]
        best = lp.topk(5)
        assert np.allclose(logprobs, best.values, atol=1e-4)
        assert tokens.tolist() == best.indices.tolist()


def test_what_is_recorded_for_stable_reinforce(model):
    (r,) = answer(model, None, [ask(PROMPTS[0], 2, temperature=1.0, seed=1, record=True)])
    for s in r.sequences:
        assert s.top is None and s.recorded.rows == 12
        tokens, logprobs = s.recorded.unpack()
        lp = alone(model, PROMPTS[0], s.tokens)[0]
        assert tokens.shape == (12, 32)
        for at in range(12):
            for token, value in zip(tokens[at], logprobs[at], strict=True):
                if np.isfinite(value):
                    assert value == pytest.approx(lp[at, token].item(), rel=2e-3, abs=2e-3)
            known = np.exp(logprobs[at][np.isfinite(logprobs[at])]).sum()
            assert known == pytest.approx(lp[at].topk(32).values.exp().sum().item(), abs=1e-3)


def test_what_the_model_thinks_of_a_prompt(model, monkeypatch):
    monkeypatch.setattr(sampling, "SCORED_AT_ONCE", 1)
    monkeypatch.setattr(sampling, "PROMPT_CHUNK", 3)  # in pieces
    prompt = PROMPTS[1]
    lp, own = alone(model, prompt[:1], prompt[1:])
    targets = np.array([[4, -1]] * 6 + [[-1, 63]])
    asks = [
        ask(
            prompt, prompt_logprobs=True, prompt_top=3, prompt_others=100, seed=1, temperature=1.0,
            prompt_targets=types.TensorData.from_numpy(targets),
        ),
        ask(prompt, prompt_logprobs=True, prompt_top=3, prompt_last_n=2),
        ask(prompt),
    ]  # fmt: skip
    whole, last, nothing = answer(model, None, asks)
    assert whole.prompt_logprobs == [None, *(pytest.approx(x, abs=1e-5) for x in own)]
    assert last.prompt_logprobs == [None] * 6 + whole.prompt_logprobs[6:]
    tokens, values = whole.prompt_top.unpack()
    assert tokens.tolist() == lp.topk(3).indices.tolist()
    assert np.allclose(values, lp.topk(3).values, atol=1e-5)
    _, values = last.prompt_top.unpack()
    assert np.isneginf(values[:5]).all() and np.isfinite(values[5:]).all()
    found = whole.prompt_targets.to_numpy()
    assert found[:6, 0] == pytest.approx(lp[:6, 4].numpy(), abs=1e-5)
    assert found[6, 1] == pytest.approx(lp[6, 63].item(), abs=1e-5)
    # Drawn from what could have come: the likeliest most often.
    drawn, values = whole.prompt_others.unpack()
    assert drawn.shape == (7, 100)
    assert values[0, 0] == pytest.approx(lp[0, drawn[0, 0]].item(), abs=1e-5)
    p = lp[0].exp()
    top = int(p.argmax())
    assert (drawn[0] == top).mean() == pytest.approx(p[top].item(), abs=0.15)
    assert nothing.prompt_logprobs is None and nothing.prompt_top is None


@pytest.mark.parametrize(
    "bad",
    [
        lambda: ask([1] * 2049),
        lambda: ask([1], max_tokens=4097),
        lambda: ask([VOCAB]),
        lambda: ask([-1, 2]),
        lambda: ask([1, 2], prompt_targets=types.TensorData.from_numpy(np.array([[1], [2]]))),
        lambda: ask([1, 2], prompt_targets=types.TensorData.from_numpy(np.array([[VOCAB]]))),
    ],
)
def test_what_cannot_be_asked(model, bad):
    with pytest.raises(APIError) as e:
        answer(model, None, [bad()])
    assert e.value.status in (413, 422)


def test_the_trained_adapter_and_the_session_are_as_before():
    s = new_session()
    nudge(s)
    before = {k: v.clone() for k, v in s.adapter_weights().items()}

    def likely():
        return answer(s.model, None, [ask(PROMPTS[0])])[0].sequences[0].logprobs

    first = likely()
    with sampling.adapter_swapped(s, {k: v * -3 for k, v in before.items()}):
        assert likely() != first
    assert likely() == first
    assert all(torch.equal(before[k], v) for k, v in s.adapter_weights().items())
