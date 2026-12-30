"""Recipes, trained for real: a tiny model behind the gateway, and chats in a made-up format."""

import json
import os
import time

import pytest
from tinker.lib.internal_client_holder import sessionless_holder_cache

from postlab import DatasetConfig, HFModelConfiguration, TrainConfig, TrainingRun, _connect
from postlab.training import run as run_module
from postlab.training.job import main
from postlab.training.settings import Recipe

from ..gateway.conftest import BASE, TOKEN, gateway  # noqa: F401
from ..recipes.test_sl_basic import FakeTokenizer

REAL_START = run_module.start


class Tiny(HFModelConfiguration):
    model_name = BASE


class Chats(DatasetConfig):
    def __init__(self, *pairs):
        self.pairs = pairs

    def input_key(self):
        return "messages"

    def label_key(self):
        return "label"

    def rows(self):
        for question, answer in self.pairs:
            yield {"messages": [{"role": "user", "content": question}], "label": answer}


DATA = Chats(("one", "a"), ("two", "bbb"), ("three", "cc"), ("four", "dddd"), ("five", "e"))
HELD_OUT = Chats(("six", "f"), ("seven", "gg"))


def config(eval_dataset=None, resume_from_checkpoint=None, dataset=DATA, **settings):
    settings = {"loss_type": "sft_loss", "global_batch_size": 2, "lr": 1e-2, **settings}
    return TrainConfig(
        dataset=dataset,
        model=Tiny(),
        recipe=Recipe(lora_rank=4, **settings),
        eval_dataset=eval_dataset,
        resume_from_checkpoint=resume_from_checkpoint,
    )


@pytest.fixture
def here(gateway, monkeypatch, tmp_path):  # noqa: F811
    """PostLab, and runs that go on in this process, once ``go`` is called."""
    # As the app gives them: in its file, and not in the environment.
    monkeypatch.delenv("TINKER_BASE_URL", raising=False)
    monkeypatch.delenv("TINKER_API_KEY", raising=False)
    monkeypatch.setenv("CFFIXED_USER_HOME", str(tmp_path / "home"))
    _connect.folder().mkdir(parents=True)
    (_connect.folder() / "scripts.json").write_text(json.dumps({"url": gateway.url, "key": TOKEN}))
    monkeypatch.setattr(run_module, "start", lambda run, _env=None: run.write())
    monkeypatch.setattr(sessionless_holder_cache, "_holders", {})  # else the last test's gateway
    return gateway


@pytest.fixture
def process(here, tmp_path, monkeypatch):
    """The real ``start``. The process has no made-up chat format, so it's given one."""
    monkeypatch.setattr(run_module, "start", REAL_START)
    (tmp_path / "sitecustomize.py").write_text(
        "import postlab._client as c\n"
        "from tests.recipes.test_sl_basic import FakeTokenizer\n"
        "c.load_tokenizer = lambda *_: FakeTokenizer()\n"
    )
    monkeypatch.setenv("PYTHONPATH", f"{tmp_path}:{os.getcwd()}")
    yield here
    for folder in run_module.runs_dir().glob("*"):  # also after a test that failed
        TrainingRun.from_id(folder.name).close()


def go(run):
    main(run.folder, FakeTokenizer())
    return TrainingRun.from_id(run.training_run_id)


def trained(**kw):
    return go(config(**kw).launch())


def adapter(here, run):
    """The weights that a finished run left behind."""
    from safetensors.numpy import load_file

    (folder,) = (
        f.parent
        for f in here.jobs.glob("*/job.json")
        if json.loads(f.read_text()).get("training_run_id") == run.training_run_id
    )
    # The gateway frees the Mac first, then copies them here: the script doesn't wait for that.
    until = time.monotonic() + 30
    while not over(folder / "progress.jsonl"):
        assert time.monotonic() < until, "the run's result never came"
        time.sleep(0.05)
    return load_file(folder / "adapter/adapter_model.safetensors")


def over(log):
    return json.loads(log.read_text().splitlines()[-1])["event"] in ("done", "cancelled", "error")
