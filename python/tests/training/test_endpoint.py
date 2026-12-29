"""Asking a trained model."""

import threading

import httpx
import pytest

from postlab import ConfigError, Endpoint, PostLabError
from postlab.training import serve
from postlab.training.endpoint import endpoints_dir

from ..gateway.conftest import BASE, TOKEN
from ..recipes.test_sl_basic import FakeTokenizer
from .conftest import trained
from .test_run import until_over

ASK = [{"role": "user", "content": "one"}]


@pytest.fixture
def asked(process):  # noqa: F811
    yield process
    for folder in endpoints_dir().glob("*"):
        Endpoint("", endpoint_id=folder.name, model_name="", requires_proxy_auth=True).stop()


@pytest.fixture
def run(here):
    run = trained(num_rollout=4)
    until_over(here)
    return run


def test_it_answers_with_what_was_learned_and_gives_the_mac_back(run, asked):
    trained_one = Endpoint.launch(run.model)
    trained_one.wait_until_ready(timeout=30)
    how = {"temperature": 0.0, "max_tokens": 6}
    learned = trained_one.chat(ASK, **how)
    assert learned["role"] == "assistant" and learned["content"]
    assert trained_one.chat(ASK, **how) == learned
    trained_one.stop()
    until_over(asked)
    assert not (endpoints_dir() / trained_one.endpoint_id).exists()

    untrained = Endpoint.launch(BASE)
    assert untrained.chat(ASK, **how) != learned


def test_a_checkpoint_and_the_same_one_twice(run, asked):
    one = Endpoint.launch(BASE, run.latest_checkpoint(), endpoint_name="mine")
    again = Endpoint.launch(BASE, run.latest_checkpoint(), endpoint_name="mine")
    assert (one.url, one.endpoint_id) == (again.url, "mine")
    with pytest.raises(PostLabError, match="already another endpoint 'mine'"):
        Endpoint.launch(BASE, endpoint_name="mine")
    other = Endpoint.launch(BASE, endpoint_name="mine", recreate_if_existing=True)
    assert other.url != one.url


def test_only_programs_with_the_key_may_ask(asked):
    url = Endpoint.launch(BASE, endpoint_name="a").url + "/v1/chat/completions"
    key = {"Authorization": f"Bearer {TOKEN}"}
    body = {"messages": ASK, "max_tokens": 2}
    assert httpx.post(url, json=body).status_code == 401
    assert (
        httpx.post(url, json=body, headers={"Authorization": "Bearer ä".encode()}).status_code
        == 401
    )
    assert httpx.post(url, json=body, headers={**key, "Origin": "http://x"}).status_code == 403
    assert httpx.post(url, json=body, headers={**key, "Host": "evil.com"}).status_code == 403
    assert httpx.post(url, json=body, headers=key, timeout=30).status_code == 200

    open_one = Endpoint.launch(BASE, endpoint_name="b", unauthenticated=True)
    page = {"Origin": "http://x"}
    refused = httpx.post(f"{open_one.url}/v1/chat/completions", json=body, headers=page)
    assert refused.status_code == 403


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        ({"stream": True}, "doesn't support stream"),
        ({"logit_bias": {}}, "doesn't support logit_bias"),
        ({"max_tokens": 5000}, "up to 1,024 tokens"),
    ],
)
def test_what_it_cannot_do_is_refused(asked, extra, why):
    with pytest.raises(RuntimeError, match=why):
        Endpoint.launch(BASE, endpoint_name="a").chat(ASK, **extra)


def test_a_wrong_model_or_place():
    with pytest.raises(ConfigError, match="mixture of experts"):
        Endpoint.launch("openai/gpt-oss-20b")
    with pytest.raises(ConfigError, match="can't be a name"):
        Endpoint.launch(BASE, endpoint_name="../x")


def test_the_mac_is_given_back_when_nobody_asks_and_had_again_later(here, monkeypatch):
    monkeypatch.setattr(serve, "IDLE_S", 0.2)
    about = {"model_name": BASE, "revision": None, "path": None}
    model = serve.Model(about, "a", FakeTokenizer())
    body = {"messages": ASK, "max_tokens": 2, "temperature": 0}
    first = model.chat(body)["choices"]
    threading.Thread(target=model.watch, daemon=True).start()
    until_over(here)
    monkeypatch.setattr(serve, "IDLE_S", 60)
    assert model.chat(body)["choices"] == first
    model.let_go()


@pytest.mark.parametrize(
    ("said", "wanted"),
    [
        ("Hello", {"content": "Hello"}),
        ("<think>\n\n</think>\n\nHello", {"content": "Hello"}),
        (
            "<think>\nA greeting.\n</think>\n\nHi",
            {"content": "Hi", "reasoning_content": "A greeting."},
        ),
        ("<think>\nIt was cut off", {"content": "", "reasoning_content": "It was cut off"}),
        ("What does <think> do?", {"content": "What does <think> do?"}),
    ],
)
def test_what_it_thought_is_apart_from_the_answer(said, wanted):
    assert serve.message(said) == {"role": "assistant", **wanted}
