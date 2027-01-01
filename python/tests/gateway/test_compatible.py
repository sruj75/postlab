"""docs/tinker-compatible.md is true: each call and setting of the library is there, with a test."""

import inspect
import pickle
import re
import typing
from pathlib import Path

import httpx
import pytest
import tinker
from tinker.lib.public_interfaces.rest_client import RestClient
from tinker.types.loss_fn_type import LossFnType

from postlab import models

from .conftest import TOKEN
from .test_saving import BATCH, PROMPT, train, trainer

TESTS = Path(__file__).parents[1]
PAGE = (TESTS.parents[1] / "docs" / "tinker-compatible.md").read_text()
CLIENTS = [tinker.ServiceClient, tinker.TrainingClient, tinker.SamplingClient, RestClient]


def rows(heading: str) -> list[list[str]]:
    """The table under it, without its first line."""
    text = re.split(r"^#+ ", PAGE.split(f"# {heading}\n")[1], maxsplit=1, flags=re.M)[0]
    lines = [line for line in text.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def names(cell: str) -> list[str]:
    return re.findall(r"`(\w+)`", cell)


def calls(client) -> dict[str, inspect.Signature]:
    public = {n: getattr(client, n) for n in dir(client) if not n.startswith("_")}
    return {
        n: inspect.signature(f)
        for n, f in public.items()
        if callable(f) and not n.endswith("_async")
    }


@pytest.mark.parametrize("client", CLIENTS, ids=lambda c: c.__name__)
def test_every_call_is_on_the_page(client):
    said = [name for row in rows(client.__name__) for name in names(row[0])]
    assert sorted(said) == sorted(calls(client))
    also = {n.removesuffix("_async") for n in dir(client) if n.endswith("_async") and n[0] != "_"}
    assert also <= set(said)


def test_the_admins_client_has_nothing_of_its_own():
    assert set(calls(tinker.AdminClient)) <= set(calls(RestClient))


def test_every_setting_is_on_the_page():
    there = {p for client in CLIENTS for s in calls(client).values() for p in s.parameters}
    for kind in (tinker.SamplingParams, tinker.AdamParams, tinker.LoraConfig):
        there |= set(kind.model_fields)
    said = [name for row in rows("Settings") for name in names(row[1])]
    assert set(said) == there - {"self", "args", "kwargs"}


def test_every_loss_is_on_the_page():
    said = [name for row in rows("Losses") for name in names(row[0])]
    assert sorted(said) == sorted(typing.get_args(LossFnType))


def test_each_line_names_a_test_that_exists():
    tables = PAGE.split("## Tinker's cookbook")[0]  # scripts/cookbook.sh shows those
    lines = [x for x in tables.splitlines() if x.startswith("| ") and "Shown by" not in x]
    assert len(lines) > 40
    for line in lines:
        ((file, name),) = re.findall(r"`(\w+/test_\w+\.py)::(test_\w+)`", line)
        assert f"def {name}(" in (TESTS / file).read_text(), line


def test_the_page_is_about_the_version_we_test_with():
    assert f"`tinker` {tinker.__version__}." in PAGE


# What a setting does


@pytest.mark.parametrize(
    "changed",
    [
        {"learning_rate": 1e-3},
        {"beta1": 0.5},
        {"beta2": 0.5},
        {"eps": 1.0},
        {"weight_decay": 10.0},
        {"grad_clip_norm": 1e-9},
    ],
    ids=lambda c: next(iter(c)),
)
def test_each_setting_of_a_step_counts(gateway, changed):
    def losses(**kw):
        client, got = trainer(gateway), []
        for _ in range(4):
            got.append(client.forward_backward(BATCH, "cross_entropy"))
            client.optim_step(tinker.AdamParams(**{"learning_rate": 1e-2, "eps": 1e-8, **kw}))
        return [one.result().metrics["loss:sum"] for one in got]

    usual, other = losses(), losses(**changed)
    assert usual[0] == pytest.approx(other[0], abs=1e-5)
    assert abs(usual[-1] - other[-1]) > 1e-4


@pytest.mark.parametrize(
    "changed",
    [
        {"rank": 8},
        {"seed": 2},
        {"train_mlp": False},
        {"train_attn": False},
    ],
    ids=lambda c: next(iter(c)),
)
def test_each_setting_of_the_model_counts(gateway, changed):
    usual, other = train(trainer(gateway), 4), train(trainer(gateway, **changed), 4)
    assert usual[0] == pytest.approx(other[0], abs=1e-4)  # nothing is learned yet
    assert abs(usual[-1] - other[-1]) > 1e-4


def test_a_last_layer_that_is_the_first_one_is_not_trained_and_it_says_so(gateway, monkeypatch):
    client = trainer(gateway)
    assert train(client, 3) == train(trainer(gateway, train_unembed=False), 3)
    path, rest = (
        client.save_state("a").result().path,
        tinker.RestClient(base_url=gateway.url, api_key=TOKEN),
    )
    for tied in (True, False):
        shape = models.Shape(2, 1.0, 0.1, tied, 8, 16, 512)
        monkeypatch.setattr(models, "shape_of", lambda _, shape=shape: shape)
        about = rest.get_weights_info_by_tinker_path(path).result()
        assert (about.train_unembed, about.train_mlp) == (not tied, True)


def test_each_setting_of_an_answer_counts(gateway):
    client = trainer(gateway)
    sampler = client.save_weights_and_get_sampling_client().result()

    def ask(count=1, **kw):
        params = tinker.SamplingParams(**{"max_tokens": 12, "seed": 5, "stop": [], **kw})
        said = sampler.sample(PROMPT, count, params).result().sequences
        return [list(one.tokens) for one in said]

    (usual,) = ask()
    assert len(usual) == 12 and ask() == [usual]
    assert len(ask(3)) == 3
    assert ask(max_tokens=5) == [usual[:5]]
    assert ask(seed=6) != [usual]
    assert ask(stop=[usual[3]])[0] == usual[: usual.index(usual[3]) + 1]
    (likeliest,) = ask(temperature=0.0)
    assert likeliest != usual and ask(temperature=0.0, seed=6) == [likeliest]
    assert ask(top_k=1) == [likeliest] and ask(top_p=1e-6) == [likeliest]


# The rest of the page


def test_calls_that_only_look(gateway):
    service = gateway.client()
    client = service.create_lora_training_client("unsloth/tiny-bnb-4bit", rank=4).result()
    sampler, rest = (
        client.save_weights_and_get_sampling_client().result(),
        tinker.RestClient(base_url=gateway.url, api_key=TOKEN),
    )
    for one in (service, client):
        assert "tinker" in one.get_console_url()  # not ours, and nobody is asked
    for one in (service, client, sampler, rest):
        one.get_telemetry()
    assert sampler.get_base_model() == "unsloth/tiny-bnb-4bit"
    sampler.on_queue_state_change(None, None)
    runs = [rest.list_training_runs(access_scope=s).result() for s in ("owned", "accessible")]
    assert runs[0].training_runs == runs[1].training_runs != []


def test_a_sampler_handed_to_another_process(gateway):
    client = trainer(gateway)
    sampler = client.save_weights_and_get_sampling_client().result()
    handle = pickle.loads(pickle.dumps(sampler.get_sampler_handle()))
    other = tinker.SamplingClient.from_sampler_handle(handle, api_key=TOKEN)
    params = tinker.SamplingParams(max_tokens=6, seed=1, stop=[])
    one, two = (s.sample(PROMPT, 1, params).result().sequences[0].tokens for s in (sampler, other))
    assert list(one) == list(two)


def test_what_does_not_work_says_so(gateway):
    publish = "training_runs/r/checkpoints/weights/a/publish"
    for method, path, why in [
        ("GET", "audit", "no audit log"),
        ("GET", "billing/usage/events", "Nothing is billed"),
        ("POST", publish, "doesn't publish"),
        ("DELETE", publish, "doesn't publish"),
    ]:
        url = f"{gateway.url}/api/v1/{path}"
        r = httpx.request(method, url, headers={"X-API-Key": TOKEN})
        assert r.status_code == 400 and why in r.json()["error"], path
    rest = tinker.RestClient(base_url=gateway.url, api_key=TOKEN)
    with pytest.raises(Exception, match=r"\w"):
        rest.whoami().result()
    dimuon = tinker.DimuonOptimizerConfig()
    with pytest.raises(tinker.TinkerError, match="Dimuon"):
        gateway.client().create_lora_training_client(
            "unsloth/tiny-bnb-4bit", rank=4, optimizer=dimuon
        ).result()
