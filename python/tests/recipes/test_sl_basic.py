"""sl_basic: dataset parsing, Tinker-style weight masks, and a short run against an engine."""

import json

import pytest

from postlab.progress import parse_line
from postlab.recipes import pirate, sl_basic
from postlab.recipes.sl_basic import DatasetError, load_examples, to_datum

from ..conftest import KEY

ROLE = {"system": 1, "user": 2, "assistant": 3}
END = 4


class FakeTokenizer:
    """Chat template: [ROLE, *chars, END] per message; generation prompt appends [3]."""

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True):
        out = []
        for m in messages:
            out += [ROLE[m["role"]], *[10 + ord(c) % 50 for c in m["content"]], END]
        return out + ([ROLE["assistant"]] if add_generation_prompt else [])


def c(text):
    return [10 + ord(ch) % 50 for ch in text]


def test_single_turn_mask_golden():
    msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]
    d, truncated = to_datum(FakeTokenizer(), msgs, max_seq_len=100)
    full = [2, *c("hi"), END, 3, *c("yo"), END]
    weights = [0, 0, 0, 0, 0, 1, 1, 1]  # prompt incl. the assistant role token is 0
    assert d.model_input.to_ints() == full[:-1]
    assert d.loss_fn_inputs["target_tokens"].data == full[1:]
    assert d.loss_fn_inputs["weights"].data == [float(w) for w in weights[1:]]
    assert truncated is False


def test_multi_turn_weights_every_assistant_turn_and_not_system():
    msgs = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "d"},
    ]
    d, _ = to_datum(FakeTokenizer(), msgs, max_seq_len=100)
    full_weights = [0, 0, 0] + [0, 0, 0] + [0, 1, 1] + [0, 0, 0] + [0, 1, 1]
    assert d.loss_fn_inputs["weights"].data == [float(w) for w in full_weights[1:]]


def test_truncation_drops_from_the_left():
    msgs = [{"role": "user", "content": "x" * 20}, {"role": "assistant", "content": "ok"}]
    d, truncated = to_datum(FakeTokenizer(), msgs, max_seq_len=8)
    assert truncated is True
    assert d.model_input.length == 8
    assert d.loss_fn_inputs["target_tokens"].data[-3:] == [*c("ok"), END]
    assert sum(d.loss_fn_inputs["weights"].data) == 3


def test_answer_longer_than_limit_is_an_error():
    msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "y" * 30}]
    with pytest.raises(DatasetError, match="too long"):
        to_datum(FakeTokenizer(), msgs, max_seq_len=8)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("not json", "line 2: not valid JSON"),
        ('{"messages": []}', "line 2: needs at least one user and one assistant message"),
        ('{"messages": [{"role": "user", "content": "hi"}]}', "line 2: needs at least one"),
        ('{"messages": [{"role": "robot", "content": "hi"}]}', "line 2: unknown role"),
        ('{"text": "hi"}', 'line 2: expected a "messages" list'),
    ],
)
def test_invalid_lines_report_line_number(tmp_path, line, message):
    good = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}
    p = tmp_path / "d.jsonl"
    p.write_text(json.dumps(good) + "\n" + line + "\n")
    with pytest.raises(DatasetError, match=message):
        load_examples(p)


def test_blank_lines_are_ignored(tmp_path):
    good = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}
    p = tmp_path / "d.jsonl"
    p.write_text("\n" + json.dumps(good) + "\n\n")
    assert len(load_examples(p)) == 1


def test_pirate_dataset_is_valid_and_eval_prompts_are_held_out():
    examples = load_examples(pirate.TRAIN_PATH)
    assert 100 <= len(examples) <= 150
    answers = [m["content"] for ex in examples for m in ex if m["role"] == "assistant"]
    not_pirate = [a for a in answers if not pirate.is_pirate(a)]
    assert not not_pirate
    questions = {m["content"] for ex in examples for m in ex if m["role"] == "user"}
    assert len(pirate.EVAL_PROMPTS) == 5
    assert not questions & set(pirate.EVAL_PROMPTS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Arr, matey!", True),
        ("Aye, ye be right.", True),
        ("Ahoy me hearties", True),
        ("Arr.", False),  # one marker is not enough
        ("The yellow array is barred.", False),  # word boundaries
        ("Mount Everest is the tallest.", False),
    ],
)
def test_is_pirate(text, expected):
    assert pirate.is_pirate(text) is expected


def test_five_step_run_emits_valid_progress(engine_url, tmp_path, monkeypatch):
    key_file = tmp_path / "key"
    key_file.write_text(KEY)
    key_file.chmod(0o600)
    lines = []
    code = sl_basic.main(
        [
            "--host",
            engine_url,
            "--key-file",
            str(key_file),
            "--data",
            str(pirate.TRAIN_PATH),
            "--base-model",
            "mlx-community/tiny",
            "--steps",
            "5",
            "--batch-size",
            "2",
            "--rank",
            "4",
            "--max-seq-len",
            "512",
        ],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 0
    events = [parse_line(line) for line in lines]
    assert [e.event for e in events] == ["started"] + ["step"] * 5 + ["done"]
    assert [e.step for e in events[1:6]] == [1, 2, 3, 4, 5]
    assert events[0].steps == 5 and events[0].examples == len(load_examples(pirate.TRAIN_PATH))
    assert events[-1].first_loss == events[1].loss


def test_bad_dataset_emits_error_event_and_exits_1(engine_url, tmp_path):
    key_file = tmp_path / "key"
    key_file.write_text(KEY)
    key_file.chmod(0o600)
    data = tmp_path / "bad.jsonl"
    data.write_text("nope\n")
    lines = []
    code = sl_basic.main(
        [
            "--host",
            engine_url,
            "--key-file",
            str(key_file),
            "--data",
            str(data),
            "--base-model",
            "mlx-community/tiny",
            "--steps",
            "1",
        ],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 1
    (event,) = [parse_line(line) for line in lines]
    assert event.event == "error" and event.code == "invalid_dataset"
    assert "line 1" in event.message


@pytest.mark.slow  # needs the cached Qwen tokenizer
def test_recipe_exits_when_parent_dies(tmp_path):
    import contextlib
    import os
    import socket
    import subprocess
    import sys
    import time

    key = tmp_path / "key"
    key.write_text(KEY)
    key.chmod(0o600)
    hang = socket.socket()  # accepts connections (backlog) but never answers: the recipe blocks
    hang.bind(("127.0.0.1", 0))
    hang.listen(4)
    host = f"http://127.0.0.1:{hang.getsockname()[1]}"

    def spawn(extra: str) -> int:
        script = (
            f"{sys.executable} -I -m postlab.recipes.sl_basic --host {host} "
            f'--key-file "{key}" --data "{pirate.TRAIN_PATH}" {extra} > /dev/null 2>&1 & echo $!'
        )
        return int(subprocess.check_output(["/bin/sh", "-c", script], text=True).strip())

    def alive_after(pid: int, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            time.sleep(0.25)
        return True

    control = spawn("")  # no --parent-pid: must keep blocking on the silent host
    watched = spawn("--parent-pid $$")
    try:
        assert alive_after(control, 8), "control exited on its own; the test proves nothing"
        assert not alive_after(watched, 1), "recipe outlived its parent"
    finally:
        for pid in (control, watched):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 9)
        hang.close()
