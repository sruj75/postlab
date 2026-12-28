"""SDK core against a real engine: Tinker-shaped calls, ordered futures, errors, config."""

import asyncio
import subprocess
import sys

import pytest

from postlab import _client
from postlab import _types as types

from ..conftest import KEY, serve_engine
from ..engine.conftest import datum

BASE = "unsloth/tiny-bnb-4bit"


def batch():
    return [datum([1, 5, 9, 13, 17], 2), datum([2, 6, 10, 14], 1)]


def test_tinker_style_loop(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    assert tc.session_id.startswith("s_") and tc.model_info["rank"] == 4
    fwd = tc.forward_backward(batch(), "cross_entropy")
    opt = tc.optim_step(types.AdamParams(learning_rate=1e-2))
    assert isinstance(fwd, _client.APIFuture)
    first = fwd.result().metrics["loss:sum"]
    assert opt.result() is not None
    later = tc.forward_backward(batch(), "cross_entropy").result().metrics["loss:sum"]
    assert later < first


def test_futures_resolve_in_submission_order(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    futures = []
    for _ in range(5):
        futures.append(tc.forward_backward(batch(), "cross_entropy"))
        futures.append(tc.optim_step(adam_params=types.AdamParams(learning_rate=1e-2)))
    futures[-1].result()
    assert all(f.done() for f in futures)  # the last one resolving implies all earlier ones did
    losses = [f.result().metrics["loss:sum"] for f in futures[0::2]]
    assert losses == sorted(losses, reverse=True)  # each step ran after the previous update


def test_futures_are_awaitable(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4)

    async def go():
        return await tc.forward_backward(batch(), "cross_entropy")

    assert asyncio.run(go()).metrics["loss:sum"] > 0

    async def go_async():
        return await tc.forward_backward(batch(), "cross_entropy").result_async()

    assert asyncio.run(go_async()).metrics["loss:sum"] > 0


def test_api_error_carries_engine_code(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4)
    with pytest.raises(_client.APIError) as e:
        tc.optim_step(types.AdamParams()).result()  # no gradients yet
    assert (e.value.status, e.value.code) == (422, "invalid_request")
    with pytest.raises(_client.APIError) as e:
        service.create_lora_training_client(base_model=BASE, rank=4)
    assert e.value.code == "busy"


def test_wrong_key_is_unauthorized(engine_url):
    bad = _client.ServiceClient(base_url=engine_url, api_key="wrong-key-000000000")
    with pytest.raises(_client.APIError) as e:
        bad.create_lora_training_client(base_model=BASE)
    assert e.value.code == "unauthorized"


def test_config_from_environment(monkeypatch, engine_url):
    monkeypatch.setenv("POSTLAB_BASE_URL", engine_url)
    monkeypatch.setenv("POSTLAB_API_KEY", KEY)
    assert _client.ServiceClient().create_lora_training_client(base_model=BASE, rank=4)


def test_missing_config_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("POSTLAB_BASE_URL", raising=False)
    monkeypatch.delenv("POSTLAB_API_KEY", raising=False)
    with pytest.raises(ValueError, match="POSTLAB_BASE_URL"):
        _client.ServiceClient()


def test_key_never_in_repr(engine_url):
    assert KEY not in repr(_client.ServiceClient(base_url=engine_url, api_key=KEY))


def test_sdk_does_not_import_the_engine_or_pytorch():
    code = (
        "import sys; from postlab import _client; _client.ServiceClient; "
        "engine = ('torch', 'peft', 'postlab.engine'); "
        "bad = [m for m in sys.modules if (m + '.').startswith(tuple(e + '.' for e in engine))]; "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-I", "-c", code], check=True)


class SlowFirstHttp:
    """Fake transport: the first call is the slowest, so any parallelism reorders the log."""

    def __init__(self):
        self.log = []

    def post(self, path, body, response_model):
        import time

        n = sum(1 for event, _ in self.log if event == "start")
        self.log.append(("start", n))
        time.sleep(0.2 if n == 0 else 0.01)
        self.log.append(("end", n))
        return response_model.model_validate({"metrics": {"n": float(n)}})


def test_calls_never_overlap_and_keep_order():
    http = SlowFirstHttp()
    tc = _client.TrainingClient(http, "s_fake", BASE, {})
    futures = [tc.optim_step() for _ in range(4)]
    assert [f.result().metrics["n"] for f in futures] == [0.0, 1.0, 2.0, 3.0]
    assert http.log == [(e, n) for n in range(4) for e in ("start", "end")]


def test_save_state_then_resume_after_restart(tmp_path):
    sessions = tmp_path / "sessions"
    with serve_engine(sessions) as url:
        tc = _client.ServiceClient(base_url=url, api_key=KEY).create_lora_training_client(
            base_model=BASE, rank=4, seed=1
        )
        for _ in range(2):
            tc.forward_backward(batch(), "cross_entropy")
            tc.optim_step(types.AdamParams(learning_rate=1e-2))
        saved = tc.save_state("step-2").result()
        assert isinstance(saved, types.SaveWeightsResponse)
        assert saved.path == f"postlab://{tc.session_id}/weights/step-2"
        sampler = tc.save_weights_for_sampler("step-2").result()
        assert sampler.path == f"postlab://{tc.session_id}/sampler_weights/step-2"
        expected = tc.forward_backward(batch(), "cross_entropy").result().metrics["loss:sum"]

    with serve_engine(sessions) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        resumed = service.create_training_client_from_state_with_optimizer(saved.path)
        assert resumed.session_id != tc.session_id
        assert resumed.base_model == BASE and resumed.model_info["rank"] == 4
        got = resumed.forward_backward(batch(), "cross_entropy").result().metrics["loss:sum"]
        assert got == expected
        resumed.close()  # frees the host; the original session's checkpoints are untouched

        weights_only = service.create_training_client_from_state(saved.path)
        got = weights_only.forward_backward(batch(), "cross_entropy").result()
        assert got.metrics["loss:sum"] == expected


def test_close_ends_the_session(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4)
    tc.close()
    with pytest.raises(_client.APIError) as e:
        tc.optim_step().result()
    assert e.value.code == "session_not_found"
    service.create_lora_training_client(base_model=BASE, rank=4)  # host is free again


def greedy(n=8):
    return types.SamplingParams(max_tokens=n, temperature=0.0)


PROMPT = types.ModelInput.from_ints([1, 5, 9])


def test_sampling_clients(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    base = service.create_sampling_client(base_model=BASE)
    assert base.model_path is None
    before = base.sample(PROMPT, 1, greedy()).result()
    assert isinstance(before, types.SampleResponse)
    assert before.sequences[0].stop_reason == "length" and len(before.sequences[0].tokens) == 8

    for _ in range(3):  # queued, not awaited: the save below must still come after them
        tc.forward_backward(batch(), "cross_entropy")
        tc.optim_step(types.AdamParams(learning_rate=5e-2))
    trained = tc.save_weights_and_get_sampling_client()
    assert trained.model_path.startswith(f"postlab://{tc.session_id}/sampler_weights/")
    after = trained.sample(prompt=PROMPT, num_samples=1, sampling_params=greedy()).result()
    assert after.sequences[0].tokens != before.sequences[0].tokens

    again = tc.create_sampling_client(trained.model_path).sample(PROMPT, 1, greedy()).result()
    assert again.sequences[0].tokens == after.sequences[0].tokens
    named = tc.save_weights_and_get_sampling_client("final")
    assert named.model_path == f"postlab://{tc.session_id}/sampler_weights/final"
    second = tc.save_weights_and_get_sampling_client()
    assert second.model_path != trained.model_path  # each unnamed save gets its own name


def test_sampling_client_needs_exactly_one_model(service):
    with pytest.raises(ValueError):
        service.create_sampling_client()
    with pytest.raises(ValueError):
        service.create_sampling_client(
            model_path="postlab://s_abc123/sampler_weights/x", base_model=BASE
        )


def test_forward_gives_the_loss_without_changing_anything(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    fwd = tc.forward(batch(), "cross_entropy").result()
    again = tc.forward(batch(), "cross_entropy").result()
    assert fwd.metrics == again.metrics
    assert [len(o["logprobs"].data) for o in fwd.loss_fn_outputs] == [4, 3]
    fb = tc.forward_backward(batch(), "cross_entropy").result()
    assert fb.metrics == fwd.metrics  # the forwards changed nothing
