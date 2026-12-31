"""The scripts in ``examples/``, as somebody starts them: a tiny model behind the gateway, and
chats in a made-up format."""

import contextlib
import json
import sys
from pathlib import Path

import pytest
import tinker
from tinker.lib.internal_client_holder import sessionless_holder_cache

from ..app.test_selftest import FakeTokenizer
from .conftest import BASE, TOKEN
from .test_trouble import DEAD

EXAMPLES = Path(__file__).parents[3] / "examples"


class Killed(BaseException):
    pass


@pytest.fixture
def start(gateway, quickly, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TINKER_BASE_URL", gateway.url)
    monkeypatch.setenv("TINKER_API_KEY", TOKEN)
    monkeypatch.setattr(sessionless_holder_cache, "_holders", {})  # else the last test's gateway
    monkeypatch.setattr(tinker.TrainingClient, "get_tokenizer", lambda _: FakeTokenizer())
    monkeypatch.chdir(tmp_path)

    def run(name, *args, killed_at=None, **replace):
        code = (EXAMPLES / name).read_text()
        for old, new in replace.items():
            assert old in code
            code = code.replace(old, new)
        monkeypatch.setattr(sys, "argv", [name, *map(str, args), "--model", BASE])
        train, calls = tinker.TrainingClient.forward_backward, []

        def once(*args, **kw):
            calls.append(1)
            if len(calls) == killed_at:
                raise Killed
            return train(*args, **kw)

        with monkeypatch.context() as m:
            m.setattr(tinker.TrainingClient, "forward_backward", once)
            with contextlib.suppress(Killed):
                exec(compile(code, name, "exec"), {"__name__": "__main__"})
        for going in gateway.runs.going.values():
            going.script.pid = DEAD
        # The Mac writes its own lines beside the script's here.
        return [x for x in capsys.readouterr().out.splitlines() if not x.startswith("{")]

    return run


def file_of(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


@pytest.fixture
def chats(tmp_path):
    rows = [{"prompt": word * 2, "completion": word} for word in "abcdefghijklmnopqr"]
    turns = [("user", "one"), ("assistant", "a"), ("user", "two"), ("assistant", "bb")]
    rows += [{"messages": [{"role": r, "content": c} for r, c in turns]}] * 2
    return file_of(tmp_path / "chats.jsonl", rows)


HOW = ("--passes", 3, "--learning-rate", 0.01, "--rank", 4, "--save-every", 4)


def held_back(said):
    return [float(line.split()[-1]) for line in said if line.startswith("held back: loss")]


def test_chat_learns_and_shows_how_far_it_is(start, chats, gateway):
    said = start("chat.py", chats, *HOW)
    before, after = held_back(said)
    assert after < before / 1.5
    (started,) = gateway.progress("started")
    steps = [e["step"] for e in gateway.progress("step")]
    assert steps == list(range(1, started["steps"] + 1)) and len(steps) == 14
    assert [e["step"] for e in gateway.progress("held_out")] == [0, 14]
    assert [e["loss"] for e in gateway.progress("held_out")] == pytest.approx(
        [before, after], abs=1e-3
    )
    assert not list(chats.parent.glob("*.state.json"))


def test_chat_that_was_killed_goes_on_to_the_same_losses(start, chats, gateway):
    calm = start("chat.py", chats, *HOW)
    cut = start("chat.py", chats, *HOW, killed_at=11)
    assert cut[-1] == calm[10]  # step 10. The newest state is of step 8
    rest = start("chat.py", chats, *HOW)
    assert rest[0].startswith("Going on after step 8")
    assert rest[1:-1] == calm[9:-1]
    assert [e["step"] for e in gateway.progress("step")] == list(range(9, 15))
    assert gateway.progress("started")[0]["steps"] == 14


def test_what_is_held_back_is_never_trained_on(start, chats, monkeypatch):
    seen = {"forward": set(), "forward_backward": set()}

    def note(name):
        call = getattr(tinker.TrainingClient, name)

        def noted(self, data, *args, **kw):
            seen[name] |= {tuple(d.model_input.to_ints()) for d in data}
            return call(self, data, *args, **kw)

        monkeypatch.setattr(tinker.TrainingClient, name, noted)

    note("forward")
    note("forward_backward")
    file_of(chats, [json.loads(line) for line in chats.read_text().splitlines()[:-2]])
    start("chat.py", chats, *HOW)
    assert len(seen["forward"]) == 1 and len(seen["forward_backward"]) == 17
    assert not seen["forward"] & seen["forward_backward"]


def test_maths_learns_what_is_rewarded(start, tmp_path, gateway):
    rows = [{"question": f"q{n}", "answer": str(n)} for n in range(20)]
    file_of(tmp_path / "sums.jsonl", rows)
    first = "def reward(answer, right):\n"
    said = start(
        "maths.py",
        *("sums.jsonl", "--steps", 12, "--questions", 4, "--tries", 8, "--tokens", 6),
        *("--learning-rate", 0.03, "--rank", 4),
        **{first: f"{first}    return answer.count('c') / 6\n"},
    )
    before, after = (float(x.split()[2][:-1]) for x in said if x.startswith("held back"))
    assert after > before + 20
    numbers = [(e["step"], e["numbers"]) for e in gateway.progress("numbers")]
    checked = [(step, n["eval/reward"]) for step, n in numbers if "eval/reward" in n]
    assert [step for step, _ in checked] == [0, 12]
    assert [100 * x for _, x in checked] == pytest.approx([before, after], abs=0.1)
    shown = [n["reward"] for _, n in numbers if "reward" in n]
    assert len(shown) == 12 and sum(shown[-3:]) > 2 * sum(shown[:3])
    assert len(gateway.progress("wrote")) >= 12


@pytest.mark.parametrize(
    "answer, right, how_good",
    [
        ("It's \\boxed{84}.", "84", 1.0),
        ("\\boxed{1} or \\boxed{1,084}", "so 7 * 12\n#### 1084", 1.0),
        ("\\boxed{84.0}", "84", 1.0),
        ("It's 84.", "84", 0.0),
        ("\\boxed{48}", "84", 0.0),
        ("\\boxed{}", "84", 0.0),
    ],
)
def test_which_answers_maths_calls_right(answer, right, how_good):
    code = (EXAMPLES / "maths.py").read_text()
    names = {}
    exec("import re\nNUMBER" + code.split("\nNUMBER")[1].split("def ask")[0], names)
    assert names["reward"](answer, right) == how_good
