"""PostLab's own recipes: your file in, and a loop that you can read and change."""

import json
import subprocess
import sys

import pytest

from postlab import ConfigError, TrainConfig, recipes
from postlab.recipes import sl_basic
from postlab.training import cli, data
from postlab.training import run as run_module
from postlab.training.settings import plan

from .conftest import DATA, Tiny, adapter, config, go

STATUS = run_module.TrainingRunStatus
QUICK = {"lora_rank": 4, "lr": 1e-2, "global_batch_size": 2}


def lines(path, *rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


@pytest.fixture
def chats_file(tmp_path):
    """The same examples as ``DATA``."""
    return lines(tmp_path / "mine.jsonl", *({"prompt": q, "completion": a} for q, a in DATA.pairs))


def started(dataset, recipe=None, **kw):
    recipe = recipe or recipes.Chat(**QUICK)
    return TrainConfig(model=Tiny(), dataset=dataset, recipe=recipe, **kw).launch()


# Your data


def test_a_file_is_read_as_the_form_reads_it(here, chats_file):
    run = started(str(chats_file))
    kept = [json.loads(x) for x in (run.folder / "train.jsonl").read_text().splitlines()]
    assert kept == sl_basic.load_examples(chats_file)
    assert run.config["dataset"] == {"hf_repo": "", "name": "mine.jsonl"}


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ('{"prompt": "a", "completion": "b"}\n\nnot json\n', "mine.jsonl, line 3: not valid JSON"),
        ('{"prompt": "a"}\n', "mine.jsonl, line 1: "),
        ("", "mine.jsonl, dataset is empty"),
    ],
)
def test_a_bad_file_is_named_by_its_line_before_anything_starts(here, tmp_path, text, why):
    path = tmp_path / "mine.jsonl"
    path.write_text(text)
    with pytest.raises(ConfigError, match=why):
        started(path)
    assert cli.every_run() == [] and not list(here.jobs.glob("*/job.json"))


def test_a_file_that_isnt_there(tmp_path):
    with pytest.raises(ConfigError, match="There's no file"):
        TrainConfig(model=Tiny(), dataset=tmp_path / "no.jsonl", recipe=recipes.Chat())


def test_how_much_is_held_back():
    rows = list(range(50))
    kept, held = data.hold_back(rows, None)
    assert len(held) == 5 and sorted(kept + held) == rows and data.hold_back(rows, None)[1] == held
    assert data.hold_back(rows[:19], None) == (rows[:19], [])  # too few to spare any
    assert len(data.hold_back(list(range(5000)), None)[1]) == 100
    assert data.hold_back(rows, 0) == (rows, [])
    with pytest.raises(ConfigError, match="leaves nothing"):
        data.hold_back(rows, 50)


def test_held_back_examples_are_never_trained_on(here, tmp_path, chats_file):
    rows = [json.loads(x) for x in chats_file.read_text().splitlines()]
    held_back = go(started(chats_file, recipes.Chat(**QUICK, hold_back=2)))
    kept, _ = data.hold_back(rows, 2)
    by_hand = go(started(lines(tmp_path / "kept.jsonl", *kept), recipes.Chat(**QUICK)))
    assert "eval/loss" in held_back.metrics and "eval/loss" not in by_hand.metrics
    a, b = adapter(here, held_back), adapter(here, by_hand)
    assert all((a[k] == b[k]).all() for k in a)


# The settings


def test_a_recipe_knows_what_is_usual_for_a_model(monkeypatch):
    settled = plan(recipes.Chat(), "any")[0]
    assert (settled.epochs, settled.batch, settled.lr) == (1, 4, 1e-4)
    monkeypatch.setitem(recipes.Chat.usual, "some/model", {"lr": 3e-4})
    assert plan(recipes.Chat(), "some/model")[0].lr == 3e-4
    assert plan(recipes.Chat(lr=1e-3), "some/model")[0].lr == 1e-3
    by_steps = plan(recipes.Chat(num_rollout=30), "any")[0]
    assert (by_steps.epochs, by_steps.steps) == (None, 30)


def test_an_unknown_recipe_is_named():
    with pytest.raises(AttributeError, match="has no recipe 'Chatt'. It has Chat"):
        recipes.Chatt  # noqa: B018


# Its code


def test_the_same_weights_as_from_the_settings_alone(here):
    a = go(config(num_epoch=1).launch())
    b = go(started(DATA))
    a, b = adapter(here, a), adapter(here, b)
    assert all((a[k] == b[k]).all() for k in a)


MINE = '''
from helper import AMOUNT
from postlab import TrainConfig
from postlab.recipes import Chat, datum, settings


@settings
class Louder(Chat):
    """Mine."""

    times: float = 1.0

    def weighed(self, examples):
        total = sum(sum(e.counts) for e in examples)
        return [datum(e, [c * self.times * AMOUNT / total for c in e.counts]) for e in examples]
'''


@pytest.fixture
def mine(tmp_path, monkeypatch):
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "helper.py").write_text("AMOUNT = 2.0\n")
    (folder / "louder.py").write_text(MINE)
    monkeypatch.syspath_prepend(str(folder))
    before = set(sys.modules)
    yield folder
    for name in set(sys.modules) - before:
        if name in ("louder", "helper", "recipe"):
            del sys.modules[name]


def test_a_recipe_of_your_own_runs_as_it_was_when_started(here, mine):
    from louder import Louder

    run = started(DATA, Louder(**QUICK, times=3.0, num_rollout=1))
    (mine / "louder.py").write_text("raise SystemExit('changed since')")
    run = go(run)
    assert run.status is STATUS.COMPLETED, run.error
    plain = go(started(DATA, recipes.Chat(**QUICK, num_rollout=1)))
    assert run.metrics["loss"] == pytest.approx(6 * plain.metrics["loss"], rel=1e-4)


def test_a_script_without_a_guard_doesnt_start_a_second_run(here, mine):
    from louder import Louder

    started_below = f"\nTrainConfig(model={Tiny.model_name!r}, dataset=__file__, recipe=Louder())"
    (mine / "louder.py").write_text(MINE + started_below + ".train()\n")
    run = go(started(DATA, Louder(**QUICK, num_rollout=1)))
    assert run.status is STATUS.COMPLETED, run.error
    assert len(cli.every_run()) == 1


def test_a_recipe_that_isnt_in_a_file_is_refused(here):
    class Inside(recipes.Chat):
        pass

    with pytest.raises(ConfigError, match="has to be at the top of its file"):
        started(DATA, Inside())
    assert cli.every_run() == []


@pytest.mark.parametrize("name", recipes.RECIPES)
def test_the_copy_is_short_and_works(name, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["recipes", "copy", name.lower()]) == 0
    text = (tmp_path / f"my_{name.lower()}.py").read_text()
    assert len(text.splitlines()) < 150
    compile(text, "copy", "exec")
    assert cli.main(["recipes", "copy", name]) == 1  # never over a file that's there
    assert "is already there" in capsys.readouterr().err
    assert cli.main(["recipes", "list"]) == 0 and f"{name}()" in capsys.readouterr().out


def test_the_copy_unchanged_gives_the_same_weights(process, chats_file, tmp_path):
    code = cli.recipe_code("Chat", Tiny.model_name, str(chats_file))
    script = tmp_path / "my_chat.py"
    script.write_text(code.replace("Chat()", f"Chat(**{QUICK!r})"))
    assert subprocess.run([sys.executable, script], timeout=60).returncode == 0
    (copied,) = cli.every_run()
    assert copied.status is STATUS.COMPLETED, copied.error
    again = started(chats_file).wait(timeout=60)
    a, b = adapter(process, copied), adapter(process, again)
    assert all((a[k] == b[k]).all() for k in a)
