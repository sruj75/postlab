"""Saved states, sampling from them, and an honest no for everything else."""

import math

import httpx
import pytest
import tinker

from postlab.gateway.runs import Runs

from .conftest import BASE, TOKEN
from .test_training import ROWS, theirs

BATCH = [theirs(*row) for row in ROWS]
ADAM = tinker.AdamParams(learning_rate=1e-2)
PROMPT = tinker.ModelInput.from_ints([3, 7, 11])


def trainer(gateway, **kw):
    kw = {"base_model": BASE, "rank": 4, "seed": 1, **kw}
    return gateway.client().create_lora_training_client(**kw).result()


def train(tc, steps):
    futures = []
    for _ in range(steps):
        futures.append(tc.forward_backward(BATCH, "cross_entropy"))
        tc.optim_step(ADAM)
    return [f.result().metrics["loss:sum"] for f in futures]


def test_carrying_on_from_a_state_is_like_never_having_stopped(gateway):
    tc = trainer(gateway)
    train(tc, 3)
    path = tc.save_state("three").result().path
    assert path == f"tinker://{tc.model_id}/weights/three"
    rest = train(tc, 4)

    again = gateway.client().create_training_client_from_state_with_optimizer(path).result()
    assert again.model_id != tc.model_id and again.get_info().lora_rank == 4
    assert train(again, 4) == pytest.approx(rest, abs=1e-5)

    fresh = gateway.client().create_training_client_from_state(path).result()
    first, *later = train(fresh, 4)
    assert first == pytest.approx(rest[0], abs=1e-5)  # the same weights
    assert later != pytest.approx(rest[1:], abs=1e-3)  # but Adam starts over


def test_a_script_with_two_runs_and_one_mac_uses_them_in_turn(gateway, monkeypatch):
    monkeypatch.setattr("postlab.gateway.runs.QUIET_S", 0.2)
    monkeypatch.setattr("postlab.gateway.runs.WAIT_S", 0.1)
    alone = train(trainer(gateway), 6)
    one, two = trainer(gateway), trainer(gateway, seed=2)
    assert train(one, 2) == pytest.approx(alone[:2], abs=1e-5)
    train(two, 1)
    waiting = one.forward_backward(BATCH, "cross_entropy")  # no step yet when it lends its Mac
    waiting.result()
    train(two, 1)
    one.optim_step(ADAM).result()
    assert train(one, 3) == pytest.approx(alone[3:], abs=1e-5)


def test_a_model_that_cannot_work_is_refused_at_once(gateway):
    with pytest.raises(tinker.BadRequestError, match="gpt-oss-20b is a mixture of experts"):
        trainer(gateway, base_model="openai/gpt-oss-20b")


def test_names(gateway):
    tc = trainer(gateway)
    tc.save_state("a").result()
    with pytest.raises(tinker.BadRequestError, match="already has a saved state 'a'"):
        tc.save_state("a").result()
    assert tc.save_state("a", overwrite=True).result().path.endswith("/a")
    assert tc.save_weights_for_sampler("a").result().path.endswith("/sampler_weights/a")
    with pytest.raises(tinker.BadRequestError, match="letters, digits"):
        tc.save_state("../a").result()
    for path in (f"tinker://{tc.model_id}/weights/b", "tinker://run-x/weights/a", "nonsense"):
        with pytest.raises(tinker.BadRequestError, match="no saved state"):
            gateway.client().create_training_client_from_state(path).result()


def test_sampling_from_the_state_it_names(gateway):
    tc = trainer(gateway)
    train(tc, 6)
    path = tc.save_weights_for_sampler("six").result().path
    before = tc.forward(BATCH, "cross_entropy").result().loss_fn_outputs[0]["logprobs"].tolist()
    train(tc, 6)

    sampler = gateway.client().create_sampling_client(model_path=path)
    tokens = ROWS[0][0]
    found = sampler.compute_logprobs(tinker.ModelInput.from_ints(tokens)).result()
    assert found[0] is None or math.isnan(found[0])
    assert found[1:] == pytest.approx(before, abs=1e-4)

    greedy = tinker.SamplingParams(max_tokens=5, temperature=0)
    a, b = (sampler.sample(PROMPT, 1, greedy).result().sequences[0] for _ in range(2))
    assert a.tokens == b.tokens and len(a.tokens) == 5 and a.stop_reason == "length"
    assert a.logprobs == pytest.approx(b.logprobs)
    stop = tinker.SamplingParams(max_tokens=5, temperature=0, stop=[a.tokens[1]])
    assert sampler.sample(PROMPT, 1, stop).result().sequences[0].stop_reason == "stop"
    warm = tinker.SamplingParams(max_tokens=3, seed=5)
    out = sampler.sample(PROMPT, 20, warm).result().sequences
    assert len(out) == 20 and len({tuple(s.tokens) for s in out}) > 5
    assert sampler.get_base_model() == BASE


def test_of_unnamed_samplers_the_newest_eight_work(gateway):
    tc = trainer(gateway)
    made = []
    for _ in range(9):
        train(tc, 1)
        made.append(tc.save_weights_and_get_sampling_client())
        made[-1].compute_logprobs(PROMPT).result()
    assert made[1].compute_logprobs(PROMPT).result()
    with pytest.raises(tinker.RequestFailedError, match="newest 8"):
        made[0].compute_logprobs(PROMPT).result()


def test_the_untrained_model_answers_too(gateway):
    tc = trainer(gateway)
    base = gateway.client().create_sampling_client(base_model=BASE)
    a = base.compute_logprobs(PROMPT).result()
    train(tc, 5)
    assert base.compute_logprobs(PROMPT).result()[1:] == pytest.approx(a[1:], abs=1e-5)
    other = gateway.client().create_sampling_client(base_model="unsloth/other-bnb-4bit")
    with pytest.raises(tinker.RequestFailedError, match="while a run with it is going"):
        other.compute_logprobs(PROMPT).result()


def test_many_questions_at_once_and_training_between_them(gateway):
    tc = trainer(gateway)
    sampler = tc.save_weights_and_get_sampling_client()
    params = tinker.SamplingParams(max_tokens=2)
    waiting = [sampler.sample(PROMPT, 1, params) for _ in range(150)]
    assert len(train(tc, 2)) == 2
    assert all(len(f.result().sequences) == 1 for f in waiting)


@pytest.mark.parametrize(
    "asked, why",
    [
        ({"topk_prompt_logprobs": 500}, "up to 128 for topk_prompt_logprobs"),
        ({"sampling_params": tinker.SamplingParams(max_tokens=2000)}, "1,024 tokens per answer"),
    ],
)
def test_sampling_that_is_not_there_yet(gateway, asked, why):
    sampler = trainer(gateway).save_weights_and_get_sampling_client()
    kw = {"num_samples": 1, "sampling_params": tinker.SamplingParams(max_tokens=2), **asked}
    with pytest.raises(tinker.BadRequestError, match=why):
        sampler.sample(PROMPT, **kw).result()


def test_reading_about_a_run(gateway):
    client = gateway.client(user_metadata={"who": "me"})
    tc = client.create_lora_training_client(
        base_model=BASE, rank=4, train_mlp=False, user_metadata={"renderer_name": "qwen3"}
    ).result()
    state = tc.save_state("a").result().path
    tc.save_weights_for_sampler("b").result()
    rest = client.create_rest_client()
    run = rest.get_training_run_by_tinker_path(state).result()
    assert run.training_run_id == tc.model_id and run.base_model == BASE and run.lora_rank == 4
    assert run.user_metadata == {"renderer_name": "qwen3"}
    assert run.last_checkpoint.tinker_path == state
    assert run.last_sampler_checkpoint.checkpoint_id == "sampler_weights/b"
    info = rest.get_weights_info_by_tinker_path(state).result()
    assert (info.base_model, info.lora_rank, info.train_mlp) == (BASE, 4, False)
    listed = rest.list_checkpoints(tc.model_id).result().checkpoints
    assert [c.checkpoint_id for c in listed] == ["weights/a", "sampler_weights/b"]


# Every public method of the SDK is on one of these lists. A new one fails the test below until
# somebody decides which.
WORKS = {
    "ServiceClient": "close create_lora_training_client create_rest_client create_sampling_client "
    "create_training_client_from_state create_training_client_from_state_with_optimizer "
    "get_server_capabilities get_telemetry",
    "TrainingClient": "create_sampling_client forward forward_backward forward_backward_custom "
    "get_info get_telemetry get_tokenizer optim_step save_state "
    "save_weights_and_get_sampling_client save_weights_for_sampler",
    "SamplingClient": "compute_logprobs create from_sampler_handle get_base_model "
    "get_sampler_handle get_telemetry get_tokenizer on_queue_state_change sample",
    "RestClient": "get_sampler get_server_capabilities get_session get_telemetry get_training_run "
    "get_training_run_by_tinker_path get_weights_info_by_tinker_path list_checkpoints",
}
# What reaches the gateway for each of the others.
REFUSED = {
    "ServiceClient": {
        "copy_weights": ("POST", "copy_weights"),
        "create_custom_loss": ("POST", "create_custom_loss"),
        "get_console_url": None,  # makes a link to Tinker's website, without asking anybody
    },
    "TrainingClient": {
        "get_console_url": None,
        "save_weights_external": ("POST", "save_weights_external"),
    },
    "SamplingClient": {},
    "RestClient": {
        "assign_session_project": ("PUT", "sessions/s/project"),
        "copy_weights": ("POST", "copy_weights"),
        "delete_checkpoint": ("DELETE", "training_runs/r/checkpoints/weights/a"),
        "delete_checkpoint_from_tinker_path": ("DELETE", "training_runs/r/checkpoints/weights/a"),
        "export_session_trace": ("GET", "sessions/s/trace_export"),
        "external_weights_upload_finish": ("POST", "external_weights_upload_finish"),
        "external_weights_upload_start": ("POST", "external_weights_upload_start"),
        "get_audit_log": ("GET", "audit"),
        "get_billing_usage": ("GET", "billing/usage/events"),
        "get_current_checkpoint_storage_usage": ("GET", "billing/usage/checkpoints/current"),
        "get_external_weights_urls": (
            "GET",
            "training_runs/r/checkpoints/weights/a/external_weights_urls",
        ),
        "list_sessions": ("GET", "sessions"),
        "list_training_runs": ("GET", "training_runs"),
        "list_user_checkpoints": ("GET", "checkpoints"),
        "publish_checkpoint_from_tinker_path": (
            "POST",
            "training_runs/r/checkpoints/weights/a/publish",
        ),
        "search_checkpoints": ("POST", "checkpoints/search"),
        "search_sessions": ("POST", "sessions/search"),
        "set_checkpoint_ttl_from_tinker_path": ("PUT", "training_runs/r/checkpoints/weights/a/ttl"),
        "unpublish_checkpoint_from_tinker_path": (
            "DELETE",
            "training_runs/r/checkpoints/weights/a/publish",
        ),
        "whoami": None,  # the SDK refuses it itself
    },
}


def test_every_method_works_or_is_refused_with_its_name(gateway):
    from tinker.lib.public_interfaces.rest_client import RestClient

    clients = [tinker.ServiceClient, tinker.TrainingClient, tinker.SamplingClient, RestClient]
    for c in clients:
        public = {
            n.removesuffix("_async")
            for n in dir(c)
            if not n.startswith("_") and callable(getattr(c, n))
        }
        works, refused = set(WORKS[c.__name__].split()), set(REFUSED[c.__name__])
        assert public == works | refused and not works & refused, c.__name__
        for call in filter(None, REFUSED[c.__name__].values()):
            method, path = call
            url = f"{gateway.url}/api/v1/{path}"
            r = httpx.request(method, url, headers={"X-API-Key": TOKEN})
            assert r.status_code == 400 and "PostLab doesn't support" in r.json()["error"], path


def test_a_named_run_that_is_carried_on_stays_one_run(gateway):
    """Our recipes do this: the same run after an interruption."""
    about = {"training_run_id": "calm-otter-1", "steps": "6", "examples": "2"}
    one = gateway.client(user_metadata=about)
    client = one.create_lora_training_client(BASE, rank=4, seed=1).result()
    train(client, 2)
    path = client.save_state("two").result().path
    train(client, 1)
    one.close("interrupted").result()

    two = gateway.client(user_metadata={**about, "step": "2"})
    client = two.create_training_client_from_state_with_optimizer(path).result()
    train(client, 1)
    path = client.save_state("three").result().path

    (folder,) = gateway.jobs.iterdir()
    events = gateway.progress()
    assert [e["step"] for e in events if e["event"] == "step"] == [1, 2, 3, 3]
    assert [e["steps"] for e in events if e["event"] == "started"] == [6, 6]
    assert [e["from_step"] for e in events if e["event"] == "resumed"] == [2]
    elapsed = [e["elapsed_s"] for e in events if e["event"] == "step"]
    assert elapsed == sorted(elapsed)

    # Both halves' states are still known after a restart.
    kept = Runs(gateway.find_place, gateway.jobs)
    assert path in kept.saved and len(kept.saved) == 2
