"""Real Qwen 0.5B 4-bit: the engine's /sample equals stock PEFT and transformers with the saved
adapter."""

import pytest

pytestmark = pytest.mark.slow


def test_engine_sample_equals_stock_peft(tmp_path):
    import torch
    from fastapi.testclient import TestClient
    from peft import PeftModel

    from postlab.app.selftest import DEFAULT_MODEL
    from postlab.chats import render, to_datum
    from postlab.engine import device
    from postlab.engine.app import create_app
    from postlab.engine.session import load_model

    key = "e2e-key-0123456789"
    auth = {"Authorization": f"Bearer {key}"}
    c = TestClient(create_app(key, sessions_dir=tmp_path))

    def ok(r):
        assert r.status_code == 200, r.text
        return r.json()

    body = {"base_model": DEFAULT_MODEL, "rank": 8, "seed": 0}
    sid = ok(c.post("/v1/sessions", json=body, headers=auth))["session_id"]
    tokenizer = c.app.state.engine.session.tokenizer
    chat = [
        {"role": "user", "content": "How do I boil an egg?"},
        {"role": "assistant", "content": "Arr matey, drop yer egg in the boilin' brine, savvy?"},
    ]
    datum, _ = to_datum(tokenizer, chat, max_seq_len=2048)
    fb = {"data": [datum.model_dump(mode="json")], "loss_fn": "cross_entropy"}
    for _ in range(4):
        ok(c.post(f"/v1/sessions/{sid}/forward_backward", json=fb, headers=auth))
        opt = {"adam_params": {"learning_rate": 5e-4}}
        ok(c.post(f"/v1/sessions/{sid}/optim_step", json=opt, headers=auth))
    route = f"/v1/sessions/{sid}/save_weights_for_sampler"
    path = ok(c.post(route, json={"name": "final"}, headers=auth))["path"]

    prompt = render(tokenizer, chat[:1], add_generation_prompt=True)
    req = {
        "model_path": path,
        "prompt": {"chunks": [{"type": "encoded_text", "tokens": prompt}]},
        "num_samples": 1,
        "sampling_params": {"max_tokens": 32, "temperature": 0.0},
    }
    seq = ok(c.post("/v1/sample", json=req, headers=auth))["sequences"][0]
    engine = seq["tokens"]

    before = device.memory_bytes()
    base = dict(req, model_path=None, base_model=DEFAULT_MODEL)
    base_tokens = ok(c.post("/v1/sample", json=base, headers=auth))["sequences"][0]["tokens"]
    grew_mb = (device.memory_bytes() - before) / 2**20
    assert grew_mb < 50, f"base sampling grew memory by {grew_mb:.0f} MB (model is ~280 MB)"
    assert base_tokens != seq["tokens"], "4 steps should change the greedy answer"

    model, tok = load_model(DEFAULT_MODEL)
    model = PeftModel.from_pretrained(model, tmp_path / sid / "sampler_weights" / "final")
    ids = torch.tensor([prompt], device=model.device)
    out = model.generate(
        input_ids=ids,
        attention_mask=torch.ones_like(ids),
        max_new_tokens=32,
        do_sample=False,
        repetition_penalty=1.0,  # Qwen's own config asks for 1.1; the engine applies none
    )
    stock = out[0, len(prompt) :].tolist()
    assert engine == stock, (tok.decode(engine), tok.decode(stock))
