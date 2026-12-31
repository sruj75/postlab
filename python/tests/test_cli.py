"""The ``postlab`` command, and what it teaches coding agents."""

import re
from pathlib import Path

import pytest

import postlab
from postlab import cli

from .gateway.conftest import TOKEN, gateway  # noqa: F401
from .gateway.test_own_code import written  # noqa: F401

FILES = ["SKILL.md", "chat.py", "maths.py"]
SKILL = (cli.SKILL / "SKILL.md").read_text()


def test_the_skill_goes_where_agents_look(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path / "src")
    assert cli.main(["skills", "install"]) == 0
    ours = [tmp_path / k / "skills/postlab" for k in (".agents", ".claude")]
    for folder in ours:
        assert sorted(f.name for f in folder.iterdir()) == FILES
        assert not any(f.is_symlink() for f in folder.iterdir())
        assert [(folder / f).read_text() for f in FILES] == [
            (cli.SKILL / f).read_text() for f in FILES
        ]
    changed = ours[1] / "chat.py"
    changed.write_text("mine")
    assert cli.main(["skills", "install"]) == 1
    assert changed.read_text() == "mine" and "--force" in capsys.readouterr().err
    assert cli.main(["skills", "install", "--force"]) == 0
    assert changed.read_text() != "mine"


def test_outside_a_project_it_asks_where(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["skills", "install"]) == 1
    assert "--project-dir" in capsys.readouterr().err
    assert cli.main(["skills", "install", "--project-dir", str(tmp_path)]) == 0


def test_its_scripts_are_the_examples():
    examples = Path(__file__).parents[2] / "examples"
    for name in ("chat.py", "maths.py"):
        assert (cli.SKILL / name).read_text() == (examples / name).read_text()
        assert f"postlab start {name}" in SKILL


def test_the_skill_only_names_what_exists():
    code = "\n".join(re.findall(r"```python\n(.*?)```", SKILL.replace("\n   ", "\n"), re.S))
    compile(code, "SKILL.md", "exec")
    imported = re.findall(r"^from postlab import (.*)$", code, re.M)
    assert imported and all(hasattr(postlab, n) for line in imported for n in line.split(", "))
    for option in re.findall(r"`--(\w[\w-]*)`", SKILL.replace("--help", "")):
        assert f'"--{option}"' in (cli.SKILL / "chat.py").read_text()


def test_start_runs_a_script_or_a_program(written, monkeypatch, capsys, tmp_path):  # noqa: F811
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


@pytest.mark.parametrize(
    "url, key, why",
    [
        (None, "tml-wrong-key-0123456789", "Wrong key"),
        ("http://127.0.0.1:9", TOKEN, "Is it open"),
        ("http://127.0.0.1:9", None, "TINKER_API_KEY isn't"),
    ],
)
def test_without_postlab_nothing_starts(
    gateway,  # noqa: F811
    monkeypatch,
    capsys,
    tmp_path,
    url,
    key,
    why,
):
    monkeypatch.setattr(cli.os, "execve", lambda *_: pytest.fail("it started"))
    monkeypatch.setenv("TINKER_BASE_URL", url or gateway.url)
    monkeypatch.delenv("TINKER_API_KEY", raising=False)
    if key:
        monkeypatch.setenv("TINKER_API_KEY", key)
    (tmp_path / "mine.py").touch()
    assert cli.main(["start", str(tmp_path / "mine.py")]) == 1
    assert why in capsys.readouterr().err


@pytest.mark.parametrize("name", ["TrainConfig", "recipes", "Endpoint", "HuggingFaceDataset"])
def test_what_is_gone_says_where_to_begin(name):
    with pytest.raises(ImportError, match=f"{name} isn't in PostLab any more. Begin with a script"):
        getattr(postlab, name)
    assert name not in dir(postlab)
