"""The example at the top of SPEC-sdk, run as written against a local engine (real model)."""

import pytest

pytestmark = pytest.mark.slow


def test_spec_example_runs(tmp_path, monkeypatch):
    from postlab.engine.app import create_app

    from ..conftest import KEY, serve_engine

    monkeypatch.chdir(tmp_path)  # the example downloads into ./adapter
    app = create_app(KEY, sessions_dir=tmp_path / "sessions")
    with serve_engine(app=app) as url:
        from postlab import _client as tinker
        from postlab import _types as types
        from postlab import _weights
        from postlab.recipes.sl_basic import _render, to_datum

        service = tinker.ServiceClient(base_url=url, api_key=KEY)
        tc = service.create_lora_training_client(
            base_model="unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit", rank=32
        )
        tok = tc.get_tokenizer()
        chat = [
            {"role": "user", "content": "Hi!"},
            {"role": "assistant", "content": "Ahoy, matey!"},
        ]
        batch = [to_datum(tok, chat, 2048)[0]]
        ids = _render(tok, chat[:1], add_generation_prompt=True)  # a list of token ids

        # --- the example, verbatim from SPEC-sdk ---
        fwd = tc.forward_backward(batch, "cross_entropy")  # returns APIFuture right away
        opt = tc.optim_step(types.AdamParams(learning_rate=1e-4))
        print(fwd.result().metrics["loss:sum"])
        opt.result()

        ckpt = tc.save_state("step-50").result().path  # postlab://<sid>/weights/step-50
        sampler = tc.save_weights_and_get_sampling_client()
        out = sampler.sample(
            prompt=types.ModelInput.from_ints(ids),
            num_samples=1,
            sampling_params=types.SamplingParams(max_tokens=64, temperature=0),
        ).result()
        _weights.download(
            tinker_path=sampler.model_path, output_dir="./adapter", service_client=service
        )
        # --- end of the example ---

        assert ckpt == f"postlab://{tc.session_id}/weights/step-50"
        assert out.sequences[0].tokens
        assert sorted(p.name for p in (tmp_path / "adapter").iterdir()) == [
            "adapter_config.json",
            "adapter_model.safetensors",
        ]
