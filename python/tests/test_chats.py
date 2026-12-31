"""Chats as training data: reading the file, and which tokens count."""

import json

import pytest

from postlab.chats import DatasetError, load_examples, to_datum

from .conftest import END, ROLE, FakeTokenizer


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


class ThinkingTokenizer(FakeTokenizer):
    """Like Qwen 3's: an empty thought (8, 9) before an answer, but only before the last one."""

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True, think=True):
        out = []
        for m in messages:
            thought = [8, 9] if m is messages[-1] and m["role"] == "assistant" else []
            body = [10 + ord(c) % 50 for c in m["content"]]
            out += [ROLE[m["role"]], *thought, *body, END]
        return out + (([3] if think else [3, 8, 9]) if add_generation_prompt else [])


@pytest.mark.parametrize(("think", "last"), [(True, [0, 1, 1, 1, 1]), (False, [0, 0, 0, 1, 1])])
def test_an_answer_is_found_when_the_chat_format_changes_it_later(think, last):
    msgs = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "d"},
    ]
    d, _ = to_datum(ThinkingTokenizer(), msgs, 100, {"think": think})
    assert d.model_input.to_ints() == [
        2,
        *c("a"),
        4,
        3,
        *c("b"),
        4,
        2,
        *c("c"),
        4,
        3,
        8,
        9,
        *c("d"),
    ]
    full_weights = [0, 0, 0] + [0, 1, 1] + [0, 0, 0] + last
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


def test_only_a_newline_ends_a_line(tmp_path):
    """JSON allows these inside text, and Python's splitlines() cuts there."""
    text = "one\u2028two\u2029three\x85four"
    p = tmp_path / "d.jsonl"
    turns = [{"role": "user", "content": text}, {"role": "assistant", "content": "y"}]
    row = json.dumps({"messages": turns}, ensure_ascii=False)
    p.write_text(f"{row}\r\n{row}\n", encoding="utf-8")
    assert [chat[0]["content"] for chat in load_examples(p)] == [text, text]
