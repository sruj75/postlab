"""The recipes that learn from their own answers: they try, are scored, and improve."""

import json
import math
import statistics
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from postlab import ConfigError, HuggingFaceDataset, TrainConfig, recipes
from postlab.recipes import Question, Try, same_answer
from postlab.training import cli, data, job
from postlab.training import run as run_module
from postlab.training.settings import plan

from ..conftest import KEY
from ..recipes.test_sl_basic import FakeTokenizer
from .conftest import DATA, Tiny, adapter, go
from .test_recipes import lines
from .test_run import cut_at

STATUS = run_module.TrainingRunStatus
QUICK = {
    "lora_rank": 4,
    "lr": 1e-2,
    "rollout_batch_size": 2,
    "n_samples_per_prompt": 4,
    "rollout_max_response_len": 6,
    "num_rollout": 3,
}


def many_a(args, sample, **_):
    """The tiny model writes letters. The more of the first ones, the better."""
    return sum(c <= "g" for c in sample.response) / max(len(sample.response), 1)


@pytest.fixture
def questions_file(tmp_path):
    rows = [{"question": q, "answer": a, "level": len(a)} for q, a in DATA.pairs]
    return lines(tmp_path / "questions.jsonl", *rows)


def started(dataset, recipe=None, **kw):
    recipe = recipe or recipes.Reward(reward=many_a, **QUICK)
    return TrainConfig(model=Tiny(), dataset=dataset, recipe=recipe, **kw).launch()


# Is it right?


@pytest.mark.parametrize(
    ("said", "right", "same"),
    [
        (r"So it's \boxed{96}.", "96", True),
        (r"First \boxed{12}, no: \boxed{96}", "96", True),
        (r"\boxed{12}, or was it 96?", "96", False),  # it said which one is final
        (r"\boxed{\frac{1}{2}}", r"\frac{1}{2}", True),
        (r"\boxed{\text{Paris}}", "paris", True),
        (r"\boxed{1,200}", "1200", True),
        (r"\boxed{\$1{,}200.00}", "1200", True),
        (r"\boxed{50\%}", "50", True),
        (r"\boxed{0.5}", "1/2", True),
        (r"\boxed{0.33}", "1/3", False),
        ("12 trays with 8 each are 96 rolls.", "96", True),
        ("96 rolls, not 97", "96", False),  # the last number counts
        ("That's -4.", "-4", True),
        ("a range of 3-4", "4", True),
        ("The answer is 72", "He sold 48 + 24.\n#### 72", True),
        ("It's Paris.", "Paris", False),  # without a box all of the last line has to be it
        ("I think:\nParis.", "Paris", True),
        ("<think>\n96</think>\nNo idea", "96", False),
        ("<think>\nstill thinking about 96", "96", False),
        (r"<think>a</think> \boxed{96}", "96", True),
        (r"\boxed{96", "96", False),
        ("", "96", False),
        (r"\boxed{}", "", False),
    ],
)
def test_whether_an_answer_is_right(said, right, same):
    assert same_answer(said, right) is same


# Your data


def test_questions_with_answers_can_be_written_in_the_usual_ways(tmp_path):
    asked = [{"role": "user", "content": "q"}]
    rows = [
        {"question": "q", "answer": "a"},
        {"prompt": "q", "completion": "a"},
        {"prompt": asked, "label": "a"},
        {"messages": [*asked, {"role": "assistant", "content": "a"}]},
        {"question": "q", "answer": "a", "level": 3},
        {"question": "q", "answer": 7},
    ]
    read = list(data.answered(data.JsonlFile(lines(tmp_path / "x.jsonl", *rows))))
    assert read[:4] == [{"messages": asked, "answer": "a", "more": {}}] * 4
    assert read[4]["more"] == {"level": 3} and read[5]["answer"] == "7"


@pytest.mark.parametrize(
    ("row", "why"),
    [
        ({"question": "q"}, 'no "answer"'),
        ({"answer": "a"}, 'no "question"'),
        ({"question": "q", "answer": ""}, 'no "answer"'),
    ],
)
def test_a_bad_question_is_named_by_its_line(tmp_path, row, why):
    file = data.JsonlFile(lines(tmp_path / "x.jsonl", {"question": "q", "answer": "a"}, row))
    with pytest.raises(ConfigError, match=f"Line 2 of x.jsonl has {why}"):
        list(data.answered(file))


def test_for_your_own_scoring_an_answer_isnt_needed(tmp_path):
    file = data.JsonlFile(lines(tmp_path / "x.jsonl", {"prompt": "q"}))
    asked = [{"role": "user", "content": "q"}]
    assert list(data.scored(file)) == [{"messages": asked, "answer": None, "more": {}}]


def test_from_hugging_face_by_its_columns(monkeypatch):
    rows = [{"messages": [{"role": "user", "content": "q"}], "label": "a", "level": 3}]
    monkeypatch.setattr(HuggingFaceDataset, "_load", lambda _: rows)
    there = HuggingFaceDataset("a/b", input_column="problem", output_column="solution")
    (read,) = data.answered(there)
    assert read["messages"][0]["content"] == "q"
    assert (read["answer"], read["more"]) == ("a", {"level": 3})


# The settings


def planned(name="RightAnswers", **kw):
    if name == "Reward":
        kw = {"reward": many_a, **kw}
    return plan(getattr(recipes, name)(**kw), Tiny.model_name)


def test_a_step_is_questions_times_answers():
    got, _ = planned(rollout_batch_size=16, n_samples_per_prompt=8, num_rollout=30)
    assert (got.batch, got.parts, got.steps, got.epochs) == (16, 1, 30, None)
    got, _ = planned(num_epoch=2)
    assert got.epochs == 2


def test_learning_from_a_few_at_a_time_is_more_steps():
    sizes = {"rollout_batch_size": 16, "n_samples_per_prompt": 8, "num_rollout": 30}
    got, _ = planned(global_batch_size=16, eval_interval=5, save_interval=10, **sizes)
    assert (got.parts, got.steps, got.eval_interval, got.save_interval) == (8, 240, 40, 80)
    assert planned(num_steps_per_rollout=4, **sizes)[0].parts == 4
    with pytest.raises(ConfigError, match="128 answers can't be split into parts of 100"):
        planned(global_batch_size=100, **sizes)
    with pytest.raises(ConfigError, match="num_steps_per_rollout"):
        planned(global_batch_size=16, num_steps_per_rollout=2, **sizes)


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"use_kl_loss": True}, "doesn't have use_kl_loss"),
        ({"async_mode": True}, "doesn't have async_mode"),
        ({"advantage_estimator": "gae"}, "doesn't have advantage_estimator"),
        ({"rm_type": "math"}, "doesn't have rm_type"),
        ({"rollout_max_response_len": 5000}, "from 1 to 1,024"),
        ({"n_samples_per_prompt": 1}, "at least 2"),
        ({"eps_clip": 0}, "eps_clip must be more than 0"),
    ],
)
def test_what_it_cant_do_is_refused_by_name(settings, why):
    with pytest.raises(ConfigError, match=why):
        planned(**settings)
        recipes.RightAnswers(**settings).validate()


def test_what_only_changes_the_display_is_said():
    assert "do nothing: capture_trace" in " ".join(planned(capture_trace=True)[1])
    assert "for RL" not in " ".join(planned(n_samples_per_prompt=4)[1])


def test_your_own_scoring_is_needed(tmp_path):
    with pytest.raises(ConfigError, match="reward=my_reward"):
        recipes.Reward().validate()
    with pytest.raises(ConfigError, match=r"RightAnswers.*recipes\.Reward"):
        recipes.RightAnswers(custom_rm_function=many_a).validate()


# How it learns


def test_the_advantages_are_the_published_ones():
    """Within each question: minus the average, over the spread (GRPO)."""
    r = recipes.RightAnswers()
    ((a, b, c, d), nothing) = r.advantages([[1.0, 0.0, 0.0, 0.0], [1.0] * 4])
    spread = statistics.stdev([1, 0, 0, 0])
    assert a == pytest.approx(0.75 / spread, rel=1e-4) and b == c == d
    assert b == pytest.approx(-0.25 / spread, rel=1e-4) and nothing == [0.0] * 4


def test_what_it_sends_is_an_average_over_answers_whatever_their_length():
    r = recipes.RightAnswers()
    question = Question([1, 2, 3], [], "x", {})
    tries = [Try([5, 6], [-1.0, -2.0], "", True), Try([7], [-3.0], "", True)]
    long, short = r.weighed([(question, t, a) for t, a in zip(tries, (0.5, -0.5), strict=True)])
    assert long.model_input.to_ints() == [1, 2, 3, 5]
    sent = {k: list(v.data) for k, v in long.loss_fn_inputs.items()}
    assert sent["target_tokens"] == [2, 3, 5, 6] and sent["logprobs"] == [0, 0, -1, -2]
    assert sent["advantages"] == [0, 0, 0.125, 0.125]  # 0.5, over 2 tokens and 2 answers
    assert short.loss_fn_inputs["advantages"].data == [0, 0, -0.25]
    # Where all answers were as good there's nothing to learn. One is sent, so it's still a step.
    same = [(question, t, 0.0) for t in tries]
    assert len(r.weighed(same)) == 1
    (only,) = r.weighed([*same, (question, tries[1], 1.0)])
    assert max(only.loss_fn_inputs["advantages"].data) == pytest.approx(1 / 3)


def test_it_gets_better_at_what_is_rewarded(here, questions_file, tmp_path):
    held_back = lines(tmp_path / "h.jsonl", {"prompt": "six"}, {"prompt": "seven"})
    recipe = recipes.Reward(
        reward=many_a, **{**QUICK, "num_rollout": 12, "n_samples_per_prompt": 8, "lr": 3e-2}
    )
    run = go(started(questions_file, recipe, eval_dataset=held_back))
    assert run.status is STATUS.COMPLETED, run.error
    shown = [(e["step"], e["numbers"]) for e in here.progress("numbers")]
    rewards = [n["reward"] for _, n in shown if "reward" in n]
    assert len(rewards) == 12 and statistics.mean(rewards[-3:]) > statistics.mean(rewards[:3]) + 0.1
    checks = [(step, n["eval/reward"]) for step, n in shown if "eval/reward" in n]
    assert [step for step, _ in checks] == [0, 12] and checks[1][1] > checks[0][1]
    assert run.metrics["reward"] == pytest.approx(rewards[-1])
    assert len(here.progress("wrote")) == 12 and here.progress("wrote")[1]["answers"] == 16
    (about,) = here.jobs.glob("*/job.json")
    assert json.loads(about.read_text())["loss"] == "ppo"
    assert run.checkpoints()


def test_right_answers_are_rewarded(here, questions_file, monkeypatch):
    """The tiny model never gets one right by itself."""
    seen = []

    def right(said, answer):
        seen.append((said, answer))
        return len(seen) % 2 == 0

    monkeypatch.setattr("postlab.training.recipes.rightanswers.same_answer", right)
    run = go(started(questions_file, recipes.RightAnswers(**QUICK)))
    assert run.status is STATUS.COMPLETED, run.error
    assert run.metrics["reward"] == 0.5 and len(seen) == 24
    assert {answer for _, answer in seen} <= {a for _, a in DATA.pairs}


def test_a_few_at_a_time_trains_too(here, questions_file):
    recipe = recipes.Reward(reward=many_a, **{**QUICK, "num_rollout": 2}, global_batch_size=2)
    run = go(started(questions_file, recipe))
    assert run.status is STATUS.COMPLETED, run.error
    assert run.step == 8 and len(here.progress("wrote")) == 2


def test_after_a_break_it_carries_on_to_the_same_weights(here, questions_file, monkeypatch):
    monkeypatch.setattr(job, "WAITS_S", (0.05,))
    monkeypatch.setattr(job, "STATE_EVERY_S", 0.0)
    recipe = recipes.Reward(reward=many_a, **{**QUICK, "num_rollout": 5})
    whole = adapter(here, go(started(questions_file, recipe)))

    def lose_the_mac(_):
        url, session = here.engine.url, here.progress("session")[-1]["session_id"]
        headers = {"Authorization": f"Bearer {KEY}"}
        httpx.delete(f"{url}/v1/sessions/{session}?keep_saved=true", headers=headers)

    cut_at(monkeypatch, 3, lose_the_mac)
    run = go(started(questions_file, recipe))
    assert run.status is STATUS.COMPLETED, run.error
    cut = adapter(here, run)
    assert all(np.allclose(whole[k], cut[k], atol=1e-5) for k in whole)


def test_a_question_with_no_room_for_its_answer_is_left_out(here, tmp_path, capsys):
    rows = [{"prompt": q} for q, _ in DATA.pairs] + [{"prompt": "x" * 2045}]
    run = go(started(lines(tmp_path / "x.jsonl", *rows)))
    assert run.status is STATUS.COMPLETED, run.error
    assert "1 of 6 examples in train.jsonl are longer than 2,042 tokens" in capsys.readouterr().out


# Your own scoring

SCRIPT = """
from postlab import TrainConfig, recipes
from scoring import own_reward

async def slow_reward(args, sample, **kwargs):
    import asyncio
    await asyncio.sleep(0.01)
    assert args.n_samples_per_prompt == 4 and sample.metadata["level"] == len(sample.label)
    assert sample.status in ("completed", "truncated") and sample.prompt
    assert sample.response_length <= len(sample.tokens) and sample.reward is None
    return float(sample.index)
"""


@pytest.fixture
def mine(tmp_path, monkeypatch):
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "scoring.py").write_text("def own_reward(args, sample, **kwargs):\n    return 0.25\n")
    (folder / "script.py").write_text(SCRIPT)
    monkeypatch.syspath_prepend(str(folder))
    before = set(sys.modules)
    yield folder
    for name in set(sys.modules) - before:
        if name in ("scoring", "script", "recipe"):
            del sys.modules[name]


def test_your_function_runs_as_it_was_when_started(here, mine, questions_file):
    from script import own_reward, slow_reward

    run = started(questions_file, recipes.Reward(reward=own_reward, **QUICK))
    (mine / "scoring.py").write_text("raise SystemExit('changed since')")
    del sys.modules["scoring"]
    run = go(run)
    assert run.status is STATUS.COMPLETED, run.error
    assert run.metrics["reward"] == 0.25
    (mine / "scoring.py").write_text("own_reward = None")
    run = go(started(questions_file, recipes.Reward(reward=slow_reward, **QUICK)))
    assert run.status is STATUS.COMPLETED, run.error
    assert run.metrics["reward"] == pytest.approx(3.5)  # the answers of a step are 0 to 7


def test_the_name_from_before_works_too(questions_file):
    recipe = recipes.Reward(custom_rm_function=many_a)
    recipe.validate()
    assert recipe.reward is many_a


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("return None", "gave None, not a number"),
        ("return float('nan')", "gave nan, not a number"),
        ("return sample.nothing", "AttributeError"),
    ],
)
def test_what_goes_wrong_in_it_is_said(here, mine, questions_file, body, why):
    (mine / "scoring.py").write_text(f"def own_reward(args, sample, **kwargs):\n    {body}\n")
    from script import own_reward

    run = go(started(questions_file, recipes.Reward(reward=own_reward, **QUICK)))
    assert run.status is STATUS.FAILED and "own_reward" in run.error and why in run.error


def test_a_function_that_isnt_in_a_file_is_refused(here, questions_file):
    with pytest.raises(ConfigError, match="has to be at the top of its file"):
        started(questions_file, recipes.Reward(reward=lambda args, sample: 1.0, **QUICK))
    assert cli.every_run() == []


def test_in_a_process_of_its_own(process, tmp_path):
    """As it really runs: from the user's script."""
    file = str(lines(tmp_path / "q.jsonl", *({"prompt": q} for q, _ in DATA.pairs)))
    script = tmp_path / "my_reward.py"
    script.write_text(
        textwrap.dedent(
            f"""
            from postlab import TrainConfig, recipes

            def short(args, sample, **kwargs):
                return -float(sample.response_length)

            if __name__ == "__main__":
                TrainConfig(
                    model={Tiny.model_name!r},
                    dataset={file!r},
                    recipe=recipes.Reward(reward=short, **{QUICK!r}),
                ).train()
            """
        )
    )
    assert subprocess.run([sys.executable, script], timeout=90).returncode == 0
    (run,) = cli.every_run()
    assert run.status is STATUS.COMPLETED, run.error
    assert -6 <= run.metrics["reward"] < 0


def test_words_are_what_the_model_wrote():
    fake = FakeTokenizer()
    one = Try.of(fake, SimpleNamespace(tokens=[0, 1, 4], logprobs=[-1.0] * 3, stop_reason="stop"))
    assert (one.text, one.ended) == ("abe", True) and math.isclose(sum(one.likely), -3)
