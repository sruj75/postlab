"""A script asks a saved model, or an untrained one, and nothing is being trained."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
import tinker

from .conftest import BASE, TOKEN, tiny_copies, until
from .test_saving import PROMPT, train, trainer

COLD = tinker.SamplingParams(max_tokens=70, temperature=0)


@pytest.fixture
def here(gateway):
    gateway.engine.engine.factory = tiny_copies()
    return gateway


def learned(gateway):
    """A saved state, and nothing going on any more."""
    client = gateway.client()
    tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    train(tc, 6)
    path = tc.save_weights_for_sampler("six").result().path
    until(lambda: gateway.runs.saved[path].here)
    client.close("success").result()
    until(lambda: not gateway.runs.going)
    return path


def ask(gateway, **which):
    sampler = gateway.client().create_sampling_client(**which).result()
    (said,) = sampler.sample(PROMPT, 1, COLD).result().sequences
    return list(said.tokens)


def test_a_script_samples_without_training(here):
    """An evaluation on its own, as cookbooks have them."""
    path = learned(here)
    client = here.client()
    params = tinker.SamplingParams(max_tokens=5, temperature=0)
    samplers = [
        client.create_sampling_client(model_path=path).result(),
        client.create_sampling_client(base_model=BASE).result(),
    ]
    found = [s.sample(PROMPT, 2, params).result() for s in samplers]
    assert all(len(f.sequences) == 2 for f in found)
    assert found[0].sequences[0].tokens != found[1].sequences[0].tokens
    assert len(here.runs.going) == 1  # the same Mac, for both
    client.close("success").result()


def test_those_who_ask_at_once_share_a_mac(here):
    path = learned(here)
    with ThreadPoolExecutor(6) as pool:
        found = list(pool.map(lambda _: ask(here, model_path=path), range(6)))
    assert len(found[0]) > 1 and all(one == found[0] for one in found)
    assert len(here.runs.going) == 1


def test_the_mac_is_given_back(here, monkeypatch):
    path = learned(here)
    first = ask(here, model_path=path)
    assert here.engine.engine.session is not None
    monkeypatch.setattr("postlab.runs.script.SILENT_S", 0.3)
    until(lambda: not here.runs.going and here.engine.engine.session is None)
    assert here.progress()[-1]["why"] == "Nobody asked it anything for 5 minutes."
    assert here.progress("wrote")
    abouts = [json.loads(f.read_text()) for f in here.jobs.glob("*/job.json")]
    assert [(a["name"], a["only_asks"]) for a in abouts if a["only_asks"]] == [("Asking six", True)]
    monkeypatch.setattr("postlab.runs.script.SILENT_S", 60)
    assert ask(here, model_path=path) == first
    # It isn't a run of the user's.
    r = tinker.RestClient(base_url=here.url, api_key=TOKEN)
    assert len(r.list_training_runs().result().training_runs) == 1


def test_a_run_gets_the_mac_from_one_that_only_asks(here, monkeypatch):
    monkeypatch.setattr("postlab.network.network.QUIET_S", 0.2)
    monkeypatch.setattr("postlab.network.network.WAIT_S", 0.1)
    ask(here, model_path=learned(here))
    assert len(train(trainer(here), 2)) == 2
    assert not any(run.script.only_asks for run in here.runs.going.values())


def test_a_model_of_another_shape_gets_a_mac_that_is_set_up_for_it(here, monkeypatch):
    monkeypatch.setattr("postlab.network.network.QUIET_S", 0.2)
    monkeypatch.setattr("postlab.network.network.WAIT_S", 0.1)
    path = learned(here)  # rank 4
    tc = trainer(here, rank=8)
    train(tc, 1)
    assert ask(here, model_path=path)
    assert len(train(tc, 1)) == 1
