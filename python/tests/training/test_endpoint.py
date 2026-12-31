"""Asking a trained model."""

import httpx
import openai
import pytest

from postlab import ConfigError, Endpoint, PostLabError
from postlab.gateway import chat
from postlab.training.endpoint import endpoints_dir

from ..gateway.conftest import BASE, TOKEN
from ..recipes.test_sl_basic import FakeTokenizer
from .conftest import trained
from .test_run import until_over

ASK = [{"role": "user", "content": "one"}]


@pytest.fixture
def asked(process, monkeypatch):  # noqa: F811
    monkeypatch.setattr(chat, "tokenizer_of", lambda _: FakeTokenizer())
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
        ({"logit_bias": {}}, "doesn't support logit_bias"),
        ({"messages": []}, "at least one message"),
    ],
)
def test_what_it_cannot_do_is_refused(asked, extra, why):
    with pytest.raises(RuntimeError, match=why):
        Endpoint.launch(BASE, endpoint_name="a").chat(**{"messages": ASK, **extra})


def test_a_wrong_model_or_place():
    with pytest.raises(ConfigError, match="mixture of experts"):
        Endpoint.launch("openai/gpt-oss-20b")
    with pytest.raises(ConfigError, match="can't be a name"):
        Endpoint.launch(BASE, endpoint_name="../x")


def test_it_answers_in_pieces_while_a_run_is_going(here, asked):
    client = here.client()
    training = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    endpoint = Endpoint.launch(BASE)
    how = {"temperature": 0, "max_tokens": 70}
    whole = endpoint.chat(ASK, **how)["content"]
    gpt = openai.OpenAI(base_url=f"{endpoint.url}/v1", api_key=TOKEN)
    pieces = gpt.chat.completions.create(model=BASE, messages=ASK, stream=True, **how)
    texts = [p.choices[0].delta.content or "" for p in pieces]
    assert "".join(texts) == whole and sum(map(bool, texts)) > 1
    assert training.get_info() and len(here.runs.going) == 1  # the run's Mac answered
    client.close("success").result()
