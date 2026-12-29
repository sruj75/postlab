"""Recipe helpers: sl_basic --validate-only, chat (Try it), close (Finish)."""

import io
import json
import socket

import pytest

from postlab import _client
from postlab import _types as types
from postlab.progress import parse_line
from postlab.recipes import chat, close, pirate, sl_basic

from .test_sl_basic import FakeTokenizer, write_key

BASE = "unsloth/tiny-bnb-4bit"


def closed_port_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


# --- --validate-only ---


def test_validate_only_never_contacts_the_host(tmp_path):
    lines = []
    code = sl_basic.main(
        ["--data", str(pirate.TRAIN_PATH), "--validate-only", "--max-seq-len", "512"],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 0
    (event,) = [parse_line(line) for line in lines]
    assert event.event == "validated"
    assert event.examples == len(sl_basic.load_examples(pirate.TRAIN_PATH))
    assert event.tokens > event.examples and event.truncated == 0
    assert not (tmp_path / "out").exists()


def test_validate_only_with_an_unreachable_host_still_validates(tmp_path):
    lines = []
    args = ["--host", closed_port_url(), "--key-file", str(tmp_path / "missing-key")]
    code = sl_basic.main(
        [*args, "--data", str(pirate.TRAIN_PATH), "--validate-only"],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 0 and parse_line(lines[0]).event == "validated"


def test_validate_only_counts_truncations(tmp_path):
    data = tmp_path / "d.jsonl"
    data.write_text(
        json.dumps({"prompt": "x" * 40, "completion": "ok"})
        + "\n"
        + json.dumps({"prompt": "hi", "completion": "yo"})
        + "\n"
    )
    lines = []
    code = sl_basic.main(
        ["--data", str(data), "--validate-only", "--max-seq-len", "10"],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 0
    event = parse_line(lines[0])
    assert (event.examples, event.truncated) == (2, 1)


def test_validate_only_reports_bad_lines(tmp_path):
    data = tmp_path / "d.jsonl"
    data.write_text('{"prompt": "a", "completion": "b"}\nnope\n')
    lines = []
    code = sl_basic.main(
        ["--data", str(data), "--validate-only"], tokenizer=FakeTokenizer(), emit=lines.append
    )
    assert code == 1
    event = parse_line(lines[0])
    assert event.code == "invalid_dataset" and "line 2" in event.message


def test_training_without_host_is_a_usage_error(tmp_path):
    with pytest.raises(SystemExit):
        sl_basic.main(["--data", str(pirate.TRAIN_PATH)], tokenizer=FakeTokenizer())


# --- chat ---


def trained_sampler(service):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    from ..engine.conftest import datum

    for _ in range(3):
        tc.forward_backward([datum([1, 5, 9, 13, 17], 1)], "cross_entropy")
        tc.optim_step(types.AdamParams(learning_rate=5e-2))
    return tc.save_weights_and_get_sampling_client("final").model_path


def run_chat(url, tmp_path, requests, sampler_path):
    stdin = io.StringIO(
        "".join(r if isinstance(r, str) else json.dumps(r) + "\n" for r in requests)
    )
    stdout = io.StringIO()
    code = chat.main(
        [
            "--host", url,
            "--key-file", str(write_key(tmp_path)),
            "--sampler-path", sampler_path,
            "--base-model", BASE,
        ],
        tokenizer=FakeTokenizer(),
        stdin=stdin,
        stdout=stdout,
    )  # fmt: skip
    return code, [json.loads(line) for line in stdout.getvalue().splitlines()]


def test_chat_answers_each_request_by_id_with_base_and_finetuned(service, engine_url, tmp_path):
    path = trained_sampler(service)
    msgs = [{"role": "user", "content": "hello"}]
    code, answers = run_chat(
        engine_url,
        tmp_path,
        [
            {"id": "a", "messages": msgs, "max_tokens": 6, "temperature": 0},
            {"id": 7, "messages": msgs, "max_tokens": 3, "temperature": 0},
        ],
        path,
    )
    assert code == 0  # exits cleanly on EOF
    assert [a["id"] for a in answers] == ["a", 7]
    assert set(answers[0]) == {"id", "base", "finetuned"}
    assert answers[0]["base"] != answers[0]["finetuned"]
    assert len(answers[1]["base"]) == 3  # FakeTokenizer: one character per token


def test_chat_doesnt_show_that_nothing_was_thought(service, engine_url, tmp_path, monkeypatch):
    class Thinks(FakeTokenizer):
        def decode(self, ids, skip_special_tokens=False):
            return "<think>\n\n</think>\n\nAye, <think> it is."

    monkeypatch.setitem(globals(), "FakeTokenizer", Thinks)
    asked = {"id": 1, "messages": [{"role": "user", "content": "hello"}], "max_tokens": 3}
    _, (answer,) = run_chat(engine_url, tmp_path, [asked], trained_sampler(service))
    assert answer["finetuned"] == "Aye, <think> it is."


def test_chat_reports_bad_requests_and_keeps_going(service, engine_url, tmp_path):
    path = trained_sampler(service)
    good = {"id": "ok", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 2}
    code, answers = run_chat(
        engine_url,
        tmp_path,
        ["not json\n", {"id": "x", "messages": "nope"}, {**good, "id": "big", "max_tokens": 5000}]
        + [good],
        path,
    )
    assert code == 0
    assert [a["id"] for a in answers] == [None, "x", "big", "ok"]
    assert [a["error"]["code"] for a in answers[:3]] == [
        "invalid_request",
        "invalid_request",
        "too_large",
    ]
    assert "base" in answers[3]


def test_chat_with_no_input_exits_cleanly(service, engine_url, tmp_path):
    code, answers = run_chat(engine_url, tmp_path, [], trained_sampler(service))
    assert code == 0 and answers == []


def test_chat_with_a_run_that_has_left_the_host_loads_the_model_again(
    service, engine_url, tmp_path
):
    """What a run from code does at its end: the files stay, the memory is free."""
    path = trained_sampler(service)
    session = path.split("/")[2]
    assert run_close(engine_url, tmp_path, session, "--keep-saved")[0] == 0
    asked = {"id": 1, "messages": [{"role": "user", "content": "hello"}], "max_tokens": 6}
    asked["temperature"] = 0
    code, answers = run_chat(engine_url, tmp_path, [asked, {**asked, "id": 2}], path)
    assert code == 0 and [a.get("error") for a in answers] == [None, None]
    assert answers[0]["base"] != answers[0]["finetuned"]
    assert answers[0]["finetuned"] == answers[1]["finetuned"]
    assert not service.get_server_capabilities().busy  # and it's free again


# --- close ---


def run_close(url, tmp_path, session_id, *extra):
    stdout = io.StringIO()
    code = close.main(
        ["--host", url, "--key-file", str(write_key(tmp_path)), "--session", session_id, *extra],
        stdout=stdout,
    )
    return code, [json.loads(line) for line in stdout.getvalue().splitlines()]


def test_close_deletes_the_sessions_files(service, engine_url, tmp_path):
    tc = service.create_lora_training_client(base_model=BASE, rank=4)
    path = tc.save_weights_for_sampler("final").result().path
    code, out = run_close(engine_url, tmp_path, tc.session_id)
    assert code == 0 and out == [{"session_id": tc.session_id, "deleted": True}]
    with pytest.raises(_client.APIError) as e:
        service.create_sampling_client(model_path=path)._http.get_bytes(
            "/v1/weights/archive", params={"path": path}
        )
    assert e.value.code == "checkpoint_not_found"
    service.create_lora_training_client(base_model=BASE, rank=4)  # host is free


def test_close_of_a_session_already_gone_is_fine(engine_url, tmp_path):
    code, out = run_close(engine_url, tmp_path, "s_abc123")
    assert code == 0 and out == [{"session_id": "s_abc123", "deleted": False}]


def test_close_with_the_wrong_key_fails(engine_url, tmp_path):
    key = tmp_path / "key"
    key.write_text("wrong-key-0123456789")
    key.chmod(0o600)
    stdout = io.StringIO()
    code = close.main(
        ["--host", engine_url, "--key-file", str(key), "--session", "s_abc123"], stdout=stdout
    )
    assert code == 1
    assert json.loads(stdout.getvalue())["error"]["code"] == "unauthorized"


def test_close_takes_the_apps_parent_pid(engine_url, tmp_path):
    # The app's launcher adds --parent-pid to every Python command it runs.
    import os

    stdout = io.StringIO()
    args = ["--host", engine_url, "--key-file", str(write_key(tmp_path)), "--session", "s_abc123"]
    code = close.main([*args, "--parent-pid", str(os.getpid())], stdout=stdout)
    assert code == 0 and json.loads(stdout.getvalue())["deleted"] is False


def test_close_with_the_host_unreachable_is_an_error_line(tmp_path, monkeypatch):
    monkeypatch.setattr("postlab._client.RETRY_BUDGET_S", 0.5)  # the real budget is 60 s
    stdout = io.StringIO()
    args = ["--host", closed_port_url(), "--key-file", str(write_key(tmp_path))]
    code = close.main([*args, "--session", "s_abc123"], stdout=stdout)
    assert code == 1
    assert json.loads(stdout.getvalue())["error"]["code"] == "unavailable"


@pytest.mark.parametrize("module", ["sl_basic", "chat", "close"])
def test_every_recipe_the_app_launches_accepts_parent_pid(module, capsys):
    import importlib

    mod = importlib.import_module(f"postlab.recipes.{module}")
    with pytest.raises(SystemExit) as e:  # --help exits 0 after parsing
        mod.main(["--help"])
    assert e.value.code == 0
    assert "--parent-pid" in capsys.readouterr().out
