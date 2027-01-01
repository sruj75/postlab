"""Sampling: adapter on (model_path) or off (base_model), the same as stock PEFT, stop reasons."""

import pytest
import torch
from fastapi.testclient import TestClient
from peft import PeftModel

from postlab import _types as types
from postlab.engine.app import create_app
from postlab.engine.sampling import Choice

from .conftest import datum, tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
BASE = "unsloth/tiny-bnb-4bit"
BATCH = [datum([1, 5, 9, 13, 17, 21, 25, 29], 2), datum([2, 6, 10, 14, 18, 22], 1)]
FB = {"data": [d.model_dump(mode="json") for d in BATCH], "loss_fn": "cross_entropy"}
PROMPT = [1, 5, 9]


class FakeTokenizer:
    """Just what sampling needs: eos ids and decode. Token i decodes to "<i>"."""

    def __init__(self, eos=()):
        self.eos_token_id = list(eos)

    def decode(self, ids):
        return "".join(f"<{i}>" for i in ids)


class CountingFactory:
    def __init__(self, tie=True, tokenizer=None):
        self.inner, self.tokenizer, self.calls = tiny_factory(tie), tokenizer, 0

    def __call__(self, base_model):
        self.calls += 1
        model, _ = self.inner(base_model)
        return model, self.tokenizer


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def start(tmp_path, factory=None, rank=4, train_steps=3):
    factory = factory or CountingFactory()
    c = TestClient(create_app(KEY, factory, sessions_dir=tmp_path))
    body = {"base_model": BASE, "rank": rank, "seed": 1}
    sid = ok(c.post("/v1/sessions", json=body, headers=AUTH))["session_id"]
    train(c, sid, train_steps)
    return c, sid, factory


def sample(c, prompt=PROMPT, **kw):
    body = {
        "prompt": {"chunks": [{"type": "encoded_text", "tokens": prompt}]},
        "num_samples": kw.pop("num_samples", 1),
        "sampling_params": {"max_tokens": 12, "temperature": 0.0, **kw.pop("params", {})},
        **kw,
    }
    return c.post("/v1/sample", json=body, headers=AUTH)


def tokens(r):
    return ok(r)["sequences"][0]["tokens"]


def greedy(model, prompt, n):
    out = model.generate(input_ids=torch.tensor([prompt]), max_new_tokens=n, do_sample=False)
    return out[0, len(prompt) :].tolist()


def save_sampler(c, sid, name="final"):
    r = c.post(f"/v1/sessions/{sid}/save_weights_for_sampler", json={"name": name}, headers=AUTH)
    return ok(r)["path"]


@pytest.mark.parametrize("tie", [True, False])
def test_adapter_matches_stock_peft_at_temperature_0(tmp_path, tie):
    c, sid, _ = start(tmp_path, CountingFactory(tie))
    path = save_sampler(c, sid)
    engine = tokens(sample(c, model_path=path))
    stock, _ = tiny_factory(tie)(BASE)
    stock = PeftModel.from_pretrained(stock, tmp_path / sid / "sampler_weights" / "final")
    assert engine == greedy(stock, PROMPT, 12)
    assert engine != tokens(sample(c, base_model=BASE)), "training should change the output"


def test_base_sampling_equals_the_model_without_lora_and_loads_nothing(tmp_path):
    c, _, factory = start(tmp_path)
    base = tokens(sample(c, base_model=BASE))
    plain, _ = tiny_factory()(BASE)
    assert base == greedy(plain, PROMPT, 12)
    assert factory.calls == 1  # sampling reused the session's model; no second copy


def train(c, sid, n):
    for _ in range(n):
        ok(c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH))
        opt = {"adam_params": {"learning_rate": 5e-2}}
        ok(c.post(f"/v1/sessions/{sid}/optim_step", json=opt, headers=AUTH))


def test_sampling_leaves_training_state_untouched(tmp_path):
    c, sid, _ = start(tmp_path)
    old = save_sampler(c, sid, "old")
    train(c, sid, 2)
    before = ok(c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH))
    current = tokens(sample(c, model_path=save_sampler(c, sid, "now")))
    assert tokens(sample(c, model_path=old)) != current, "old and current must differ"
    sample(c, base_model=BASE)
    assert tokens(sample(c, model_path=save_sampler(c, sid, "again"))) == current
    after = ok(c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH))
    assert after["metrics"] == before["metrics"]


def test_checkpoint_from_another_base_model_is_422(tmp_path):
    c, sid, _ = start(tmp_path)
    path = save_sampler(c, sid)
    other = TestClient(create_app(KEY, CountingFactory(), sessions_dir=tmp_path))  # restart
    body = {"base_model": "unsloth/tiny-other-bnb-4bit", "rank": 4, "seed": 1}
    ok(other.post("/v1/sessions", json=body, headers=AUTH))
    r = sample(other, model_path=path)
    assert r.status_code == 422 and "base model" in r.json()["error"]["message"]


def test_older_checkpoint_gives_its_own_output(tmp_path):
    c, sid, _ = start(tmp_path, train_steps=0)
    untrained = save_sampler(c, sid, "step-0")
    train(c, sid, 3)
    trained = save_sampler(c, sid, "step-3")
    # rank-4 LoRA starts with lora_b = 0, so step-0 is the base model
    assert tokens(sample(c, model_path=untrained)) == tokens(sample(c, base_model=BASE))
    assert tokens(sample(c, model_path=trained)) != tokens(sample(c, model_path=untrained))


def test_length_stop_reason(tmp_path):
    c, _, _ = start(tmp_path)
    seq = ok(sample(c, base_model=BASE, params={"max_tokens": 5}))["sequences"][0]
    assert seq["stop_reason"] == "length" and len(seq["tokens"]) == 5
    assert len(seq["logprobs"]) == 5 and all(lp <= 0 for lp in seq["logprobs"])


def test_stop_token_ids(tmp_path):
    c, _, _ = start(tmp_path)
    free = tokens(sample(c, base_model=BASE))
    stop_at = free[2]
    first = free.index(stop_at)
    seq = ok(sample(c, base_model=BASE, params={"stop": [stop_at]}))["sequences"][0]
    assert seq["stop_reason"] == "stop"
    assert seq["tokens"] == free[: first + 1]  # the stop token is included, like Tinker


def test_eos_stops_and_string_stops(tmp_path):
    free = tokens(sample(start(tmp_path / "a")[0], base_model=BASE))
    eos = free[3]
    c, _, _ = start(tmp_path / "b", CountingFactory(tokenizer=FakeTokenizer(eos=[eos])))
    seq = ok(sample(c, base_model=BASE))["sequences"][0]
    assert seq["stop_reason"] == "stop" and seq["tokens"][-1] == eos
    assert seq["tokens"] == free[: free.index(eos) + 1]

    c, _, _ = start(tmp_path / "c", CountingFactory(tokenizer=FakeTokenizer()))
    text = f"<{free[1]}><{free[2]}>"
    seq = ok(sample(c, base_model=BASE, params={"stop": [text]}))["sequences"][0]
    assert seq["stop_reason"] == "stop"
    assert FakeTokenizer().decode(seq["tokens"]).endswith(text)


def test_string_stop_without_tokenizer_is_422(tmp_path):
    c, _, _ = start(tmp_path)
    assert sample(c, base_model=BASE, params={"stop": "\n"}).status_code == 422


def test_seed_makes_sampling_reproducible(tmp_path):
    c, _, _ = start(tmp_path)
    params = {"temperature": 1.0, "seed": 7, "max_tokens": 16}
    a = ok(sample(c, base_model=BASE, num_samples=3, params=params))["sequences"]
    b = ok(sample(c, base_model=BASE, num_samples=3, params=params))["sequences"]
    assert [s["sequence_id"] for s in a] == ["q_0", "q_1", "q_2"]
    assert [s["tokens"] for s in a] == [s["tokens"] for s in b]
    assert len({tuple(s["tokens"]) for s in a}) > 1  # samples within one request differ


def test_sampling_errors(tmp_path):
    idle = TestClient(create_app(KEY, CountingFactory(), sessions_dir=tmp_path / "idle"))
    r = sample(idle, base_model=BASE)
    assert r.status_code == 404 and r.json()["error"]["code"] == "session_not_found"

    c, sid, _ = start(tmp_path / "s")
    assert sample(c, base_model="unsloth/other-bnb-4bit").status_code == 422
    assert sample(c, model_path=f"postlab://{sid}/sampler_weights/nope").status_code == 404
    assert sample(c, model_path=f"postlab://{sid}/sampler_weights/../x").status_code == 422
    assert sample(c, prompt=[], base_model=BASE).status_code == 422
    both = sample(c, base_model=BASE, model_path=f"postlab://{sid}/sampler_weights/x")
    assert both.status_code == 422
    assert c.post("/v1/sample", json={}, headers={}).status_code == 401


def test_checkpoint_with_a_different_rank_is_422(tmp_path):
    c, sid, _ = start(tmp_path, rank=8)
    rank8 = save_sampler(c, sid)
    restarted, _, _ = start(tmp_path, rank=4)  # same folder, new engine, rank-4 session
    r = sample(restarted, model_path=rank8)
    assert r.status_code == 422 and "does not match" in r.json()["error"]["message"]


def test_top_k_and_top_p_limit_the_choice():
    logprobs = torch.tensor([0.1, 0.5, 0.3, 0.1]).log()

    def picks(**kw):
        choice = Choice([types.SamplingParams(**kw)] * 201, "cpu")
        numbers = torch.linspace(1e-6, 1, 201)[:, None]
        return set(choice.pick(logprobs.expand(201, 4), numbers)[:, 0].tolist())

    assert picks() == {0, 1, 2, 3}
    assert picks(top_k=2) == {1, 2}
    assert picks(top_p=0.6) == {1, 2}  # 0.5 isn't enough on its own, so the next one joins
    assert picks(top_p=0.4) == {1}  # the most likely token always stays
    assert picks(temperature=0.0) == {1}


@pytest.mark.parametrize("piece", [2, 3, 4, 128])
def test_prompt_logprobs_match_the_plain_model_and_the_named_adapter(tmp_path, monkeypatch, piece):
    monkeypatch.setattr("postlab.engine.sampling.SCORED_AT_ONCE", piece)
    monkeypatch.setattr("postlab.engine.sampling.PROMPT_CHUNK", 2 * piece)
    c, sid, _ = start(tmp_path)
    text = [1, 5, 9, 13, 17, 21, 25]
    saved = save_sampler(c, sid)
    train(c, sid, 3)  # the session moves on; the saved adapter must be the one that answers

    def expected(model):
        with torch.no_grad():
            lp = model(input_ids=torch.tensor([text])).logits[0].log_softmax(-1)
        return [lp[i, t].item() for i, t in enumerate(text[1:])]

    plain, _ = tiny_factory()(BASE)
    trained = PeftModel.from_pretrained(
        tiny_factory()(BASE)[0], tmp_path / sid / "sampler_weights" / "final"
    )
    before = ok(c.post(f"/v1/sessions/{sid}/forward", json=FB, headers=AUTH))
    for which, model in (({"base_model": BASE}, plain), ({"model_path": saved}, trained)):
        got = ok(sample(c, prompt=text, prompt_logprobs=True, params={"max_tokens": 1}, **which))
        assert got["prompt_logprobs"][0] is None
        assert got["prompt_logprobs"][1:] == pytest.approx(expected(model), abs=1e-5)
        assert len(got["sequences"][0]["tokens"]) == 1
    assert ok(c.post(f"/v1/sessions/{sid}/forward", json=FB, headers=AUTH)) == before


@pytest.mark.parametrize("prompt", [[7], [1, 5, 9, 13, 17, 21, 25]])
def test_how_likely_a_text_is_needs_it_worked_through_once(tmp_path, monkeypatch, prompt):
    """A script that only wants that asks for one token, which nobody looks at. It's right too."""
    monkeypatch.setattr("postlab.engine.sampling.SCORED_AT_ONCE", 3)
    monkeypatch.setattr("postlab.engine.sampling.PROMPT_CHUNK", 6)
    c, _, _ = start(tmp_path, train_steps=0)
    ask = {"prompt": prompt, "base_model": BASE, "num_samples": 5}
    warm = {"temperature": 1.0, "seed": 4}
    usual = ok(sample(c, **ask, params={"max_tokens": 1, **warm}))["sequences"]

    def not_again(*_):
        raise AssertionError("worked through a second time")

    monkeypatch.setattr("postlab.engine.sampling._start", not_again)
    got = ok(sample(c, **ask, prompt_logprobs=True, params={"max_tokens": 1, **warm}))["sequences"]
    assert [s["tokens"] for s in got] == [s["tokens"] for s in usual]
    assert [s["logprobs"][0] for s in got] == pytest.approx([s["logprobs"][0] for s in usual])


def test_prompt_logprobs_only_when_asked_for(tmp_path):
    c, _, _ = start(tmp_path, train_steps=0)
    assert ok(sample(c, base_model=BASE))["prompt_logprobs"] is None
