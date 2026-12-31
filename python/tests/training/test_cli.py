import json
import os
import re
import time
import warnings

from postlab import TrainingRun
from postlab.training import cli
from postlab.training import run as run_module

from .conftest import HELD_OUT, config, trained


def test_list_get_recipe(here, capsys):
    assert cli.main(["run", "list"]) == 0
    assert "No runs yet." in capsys.readouterr().out
    run = trained(num_rollout=2, eval_dataset=HELD_OUT)
    other = config().launch()  # never goes on
    capsys.readouterr()

    cli.main(["run", "list", "--json"])
    runs = {r["run_id"]: r for r in json.loads(capsys.readouterr().out)}
    assert runs[run.training_run_id]["status"] == "completed"
    assert runs[run.training_run_id]["metrics"].keys() == {"loss", "lr", "eval/loss"}
    assert runs[other.training_run_id]["status"] == "failed"
    cli.main(["run", "list", "--status", "completed"])
    out = capsys.readouterr().out
    assert run.training_run_id in out and other.training_run_id not in out and "2/2" in out
    assert "HELD OUT" in out and f"{run.metrics['eval/loss']:.3g}" in out

    cli.main(["run", "get", run.training_run_id])
    out = capsys.readouterr().out
    assert run.latest_checkpoint().path in out and "eval/loss" in out
    cli.main(["run", "recipe", run.training_run_id, "-j"])
    assert json.loads(capsys.readouterr().out)["lora_rank"] == 4


def test_logs(here, capsys):
    run = trained(num_rollout=1)
    (run.folder / "run.log").write_text("one\nstep 1/2\nstep 2/2\n")
    capsys.readouterr()
    cli.main(["run", "logs", run.training_run_id, "--tail", "2"])
    assert capsys.readouterr().out == "step 1/2\nstep 2/2\n"
    cli.main(["run", "logs", "-f", run.training_run_id, "--search", "ONE"])
    assert capsys.readouterr().out == "one\n"


def test_resume(here, capsys, monkeypatch):
    done = trained(num_rollout=1)
    assert cli.main(["run", "resume", done.training_run_id]) == 1
    assert "is complete" in capsys.readouterr().err
    cut = config(num_rollout=2).launch()
    started = []
    monkeypatch.setattr(cli, "start", started.append)
    assert cli.main(["run", "resume", cut.training_run_id]) == 0
    assert [r.training_run_id for r in started] == [cut.training_run_id]
    assert cli.main(["run", "get", "nobody"]) == 1
    assert "no training run 'nobody'" in capsys.readouterr().err


def test_cleanup_only_deletes_old_runs_that_failed(here, capsys):
    done, new, old = trained(num_rollout=1), config().launch(), config().launch()
    for run in (done, old):
        run = TrainingRun.from_id(run.training_run_id)
        run.created_at = int(time.time()) - 8 * 86400
        run.write()
    cli.main(["cleanup", "--dry-run"])
    assert old.folder.exists()
    cli.main(["cleanup"])
    assert "Deleted 1." in capsys.readouterr().out
    assert sorted(os.listdir(run_module.runs_dir())) == sorted(
        [done.training_run_id, new.training_run_id]
    )


def test_the_skill_goes_where_agents_look(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path / "src")
    assert cli.main(["skills", "install"]) == 0
    ours = [tmp_path / k / "skills/postlab/SKILL.md" for k in (".agents", ".claude")]
    assert [p.read_text() for p in ours] == [cli.SKILL.read_text()] * 2
    ours[0].write_text("mine")
    assert cli.main(["skills", "install"]) == 1
    assert ours[0].read_text() == "mine" and "--force" in capsys.readouterr().err
    assert cli.main(["skills", "install", "--force"]) == 0


def test_the_skill_only_names_what_exists():
    import postlab
    from postlab import recipes

    code = "\n".join(re.findall(r"```python\n(.*?)```", cli.SKILL.read_text(), re.S))
    imported = re.findall(r"^from postlab import (.*)$", code, re.M)
    assert imported and all(hasattr(postlab, n) for line in imported for n in line.split(", "))
    assert (used := re.findall(r"recipes\.(\w+)", code)) and all(n in dir(recipes) for n in used)


def test_the_skills_way_to_see_the_models_says_nothing_else(here):
    from postlab import RestClient

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        found = RestClient().get_server_capabilities().result().supported_models
    assert "Qwen/Qwen3-0.6B" in [m.model_name for m in found]


def test_start_runs_a_script_or_a_program(here, monkeypatch, capsys, tmp_path):
    ran = []
    monkeypatch.setattr(cli.os, "execve", lambda *of: ran.append(of))
    script = tmp_path / "mine.py"
    script.touch()
    assert cli.main(["start", str(script), "--fast"]) == 0
    assert cli.main(["start", "tinker", "run", "list"]) == 0
    (python, one, env), (_, other, _) = ran
    assert one == [python, str(script), "--fast"] and env["TINKER_BASE_URL"]
    assert other[0].endswith("/tinker") and other[1:] == ["run", "list"]
    for nothing in ("not_there.py", "no-such-program"):
        assert cli.main(["start", nothing]) == 1
        assert f"There's no file {nothing}" in capsys.readouterr().err
