"""The engine process: key file rules, ready line, random port, exits with its parent."""

import json
import os
import subprocess
import sys
import time

import httpx
import pytest

from postlab._keys import read_key

KEY = "k" * 32


def write_key(tmp_path, mode=0o600, key=KEY):
    p = tmp_path / "key"
    p.write_text(key)
    p.chmod(mode)
    return p


def test_key_file_must_be_private(tmp_path):
    with pytest.raises(SystemExit):
        read_key(write_key(tmp_path, mode=0o644))


def test_key_must_not_be_short(tmp_path):
    with pytest.raises(SystemExit):
        read_key(write_key(tmp_path, key="short"))


def test_key_is_read_and_stripped(tmp_path):
    assert read_key(write_key(tmp_path, key=KEY + "\n")) == KEY


def start_engine(key_file, *extra):
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-m",
            "postlab.engine",
            "--key-file",
            str(key_file),
            "--port",
            "0",
            *extra,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def read_ready(proc, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        event = json.loads(line)
        if event["event"] == "engine_ready":
            return event
    raise AssertionError(f"no engine_ready line; stderr: {proc.stderr.read()}")


def test_engine_process_prints_ready_and_serves_health(tmp_path):
    proc = start_engine(write_key(tmp_path))
    try:
        ready = read_ready(proc)
        assert ready["port"] > 0
        base = f"http://127.0.0.1:{ready['port']}"
        assert httpx.get(f"{base}/v1/health").json()["ok"] is True
        r = httpx.post(f"{base}/v1/sessions", json={"base_model": "x"})
        assert r.status_code == 401
    finally:
        proc.terminate()
        proc.wait(10)


def test_engine_exits_when_parent_dies(tmp_path):
    # A shell parent that starts the engine and exits right away.
    key = write_key(tmp_path)
    script = (
        f'{sys.executable} -I -m postlab.engine --key-file "{key}" --port 0 '
        f'--parent-pid $$ > "{tmp_path}/out" 2>&1 & echo $!'
    )
    pid = int(subprocess.check_output(["/bin/sh", "-c", script], text=True).strip())
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.25)
    else:
        os.kill(pid, 9)
        raise AssertionError("engine outlived its parent")
    assert "parent_gone" in (tmp_path / "out").read_text()


def test_engine_survives_a_launcher_in_between_while_app_lives(tmp_path):
    """Dev mode is app -> uv -> python: --parent-pid is the app, not the direct parent."""
    key = write_key(tmp_path)
    app = subprocess.Popen(["/bin/sleep", "30"])  # stands in for the app
    launcher = subprocess.Popen(  # stands in for uv: a shell that runs the engine as its child
        [
            "/bin/sh",
            "-c",
            f'{sys.executable} -I -m postlab.engine --key-file "{key}" --port 0 '
            f"--parent-pid {app.pid}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = read_ready(launcher)
        time.sleep(2.5)  # several watcher intervals
        assert httpx.get(f"http://127.0.0.1:{ready['port']}/v1/health").status_code == 200
        app.kill()
        app.wait()
        deadline = time.time() + 10
        while time.time() < deadline and launcher.poll() is None:
            time.sleep(0.25)
        assert launcher.poll() is not None, "engine kept running after the app died"
    finally:
        app.kill()
        launcher.kill()


def test_flags_reach_the_engine_and_binding_is_local(tmp_path):
    proc = start_engine(write_key(tmp_path), "--max-model-gb", "3.5", "--only-on-power")
    try:
        ready = read_ready(proc)
        assert ready["addresses"][0] == "127.0.0.1"
        assert "0.0.0.0" not in ready["addresses"]
        assert all(a == "127.0.0.1" or a.startswith("100.") for a in ready["addresses"])
        base = f"http://127.0.0.1:{ready['port']}"
        info = httpx.get(f"{base}/v1/info", headers={"Authorization": f"Bearer {KEY}"}).json()
        assert info["max_model_gb"] == 3.5
    finally:
        proc.terminate()
        proc.wait(10)


def test_bind_lan_listens_on_every_interface(tmp_path):
    proc = start_engine(write_key(tmp_path), "--bind-lan")
    try:
        ready = read_ready(proc)
        assert ready["addresses"] == ["0.0.0.0"]
        assert httpx.get(f"http://127.0.0.1:{ready['port']}/v1/health").status_code == 200
    finally:
        proc.terminate()
        proc.wait(10)
