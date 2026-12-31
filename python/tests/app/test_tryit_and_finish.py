"""What the app starts: Try it and Finish."""

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time

import pytest

from postlab import _client
from postlab import _types as types
from postlab.app import finish, tryit

from ..conftest import FakeTokenizer, write_key

BASE = "unsloth/tiny-bnb-4bit"


def closed_port_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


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
    code = tryit.main(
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
    code = finish.main(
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
    code = finish.main(
        ["--host", engine_url, "--key-file", str(key), "--session", "s_abc123"], stdout=stdout
    )
    assert code == 1
    assert json.loads(stdout.getvalue())["error"]["code"] == "unauthorized"


def test_close_takes_the_apps_parent_pid(engine_url, tmp_path):
    # The app's launcher adds --parent-pid to every Python command it runs.
    stdout = io.StringIO()
    args = ["--host", engine_url, "--key-file", str(write_key(tmp_path)), "--session", "s_abc123"]
    code = finish.main([*args, "--parent-pid", str(os.getpid())], stdout=stdout)
    assert code == 0 and json.loads(stdout.getvalue())["deleted"] is False


def test_close_with_the_host_unreachable_is_an_error_line(tmp_path, monkeypatch):
    monkeypatch.setattr("postlab._client.RETRY_BUDGET_S", 0.5)  # the real budget is 60 s
    stdout = io.StringIO()
    args = ["--host", closed_port_url(), "--key-file", str(write_key(tmp_path))]
    code = finish.main([*args, "--session", "s_abc123"], stdout=stdout)
    assert code == 1
    assert json.loads(stdout.getvalue())["error"]["code"] == "unavailable"


@pytest.mark.parametrize("module", ["tryit", "finish"])
def test_everything_the_app_starts_accepts_parent_pid(module, capsys):
    import importlib

    mod = importlib.import_module(f"postlab.app.{module}")
    with pytest.raises(SystemExit) as e:  # --help exits 0 after parsing
        mod.main(["--help"])
    assert e.value.code == 0
    assert "--parent-pid" in capsys.readouterr().out


def test_it_exits_when_its_parent_dies(tmp_path):
    key = write_key(tmp_path)
    hang = socket.socket()  # accepts connections (backlog) but never answers: it blocks
    hang.bind(("127.0.0.1", 0))
    hang.listen(4)
    host = f"http://127.0.0.1:{hang.getsockname()[1]}"

    def spawn(extra: str) -> int:
        script = (
            f'"{sys.executable}" -I -m postlab.app.finish --host {host} --key-file "{key}" '
            f"--session s_abc123 {extra} > /dev/null 2>&1 & echo $!"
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
        assert not alive_after(watched, 1), "it outlived its parent"
    finally:
        for pid in (control, watched):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 9)
        hang.close()
