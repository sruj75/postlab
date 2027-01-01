"""``python -m postlab.gateway``: the app's helper process, driven the way the app drives it."""

import json
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import tinker

from ..conftest import KEY, serve_engine
from ..network.conftest import mac
from .conftest import BASE, TOKEN
from .test_saving import train


class Helper:
    def __init__(self, jobs, *extra):
        self.jobs, self.lines = jobs, []
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "postlab.gateway", "--jobs", jobs, "--port", "0", *extra],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def send(self, **command):
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()

    def next(self, kind):
        while line := self.proc.stdout.readline():
            self.lines.append(line)
            event = json.loads(line)
            if event["event"] == kind:
                return event
        raise AssertionError(self.proc.stderr.read())

    def ready(self):
        self.send(cmd="key", key=TOKEN)
        self.url = f"http://127.0.0.1:{self.next('ready')['port']}"
        return self

    def hears(self, *macs):
        """Which Macs there are, as the app says it (desktop/crates/core/tests/app.rs)."""
        self.send(cmd="macs", version="0.5.0", new=False, macs=macs, own=None, own_for=[])

    def client(self, **kw):
        return tinker.ServiceClient(base_url=self.url, api_key=TOKEN, **kw)

    def quit(self):
        self.proc.stdin.close()
        self.lines += self.proc.stdout.readlines()
        assert self.proc.wait(20) == 0, self.proc.stderr.read()


@pytest.fixture
def start(tmp_path):
    helpers = []

    def start():
        helpers.append(Helper(tmp_path / "jobs"))
        return helpers[-1].ready()

    yield start
    for h in helpers:
        h.proc.kill()
        h.proc.wait(5)


def there(name, url=None, online=True, id=None, **says):
    one = mac(id or name, online, **says).model_dump()
    return one | {"name": name, "url": url, "key": KEY}


def create(helper, **kw):
    """The call waits until the run has a Mac, so it's made on the side."""
    return helper.client(**kw).create_lora_training_client(base_model=BASE, rank=4, seed=1)


def busy(url):
    headers = {"Authorization": f"Bearer {KEY}"}
    return httpx.get(f"{url}/v1/info", headers=headers).json()["busy"]


def waits(helper):
    """Why the run has no Mac yet."""
    while (said := helper.next("progress")["progress"])["event"] != "waiting":
        pass
    return said


def test_gets_a_mac_and_goes_on_from_a_state_after_a_restart(start, engine_url, tmp_path):
    one = start()
    making = create(one, display_name="my first")
    one.hears(there("Asha's MacBook", engine_url))
    tc = making.result()
    train(tc, 2)
    path = tc.save_state("two").result().path
    expected = train(tc, 2)
    one.quit()
    assert not busy(engine_url)
    assert json.loads(one.lines[-1])["progress"]["why"] == "PostLab was quit."
    assert KEY not in "".join(one.lines) and KEY not in one.proc.stderr.read()

    two = start()
    two.hears(there("Ravi's iMac", engine_url))  # not the one that had it: the state is here
    tc = two.client().create_training_client_from_state_with_optimizer(path).result()
    assert train(tc, 2) == pytest.approx(expected, abs=1e-5)


def test_no_mac_and_the_script_gets_every_reason(start, engine_url):
    helper = start()
    old = there("Asha's MacBook", engine_url, version="0.1")
    helper.hears(old, there("Ravi's iMac", online=False))
    with pytest.raises(tinker.RequestFailedError, match="another version.*offline"):
        create(helper).result()
    assert helper.next("progress")["progress"] == {
        "event": "error",
        "code": "no_mac",
        "message": "No Mac could take this job. Asha's MacBook: has another version of PostLab. "
        "Ravi's iMac: offline.",
    }


def test_every_mac_is_busy_and_the_run_waits(start, engine_url):
    helper = start()
    helper.hears(there("Asha's MacBook", engine_url, busy=True))
    making = create(helper, display_name="patient")
    why = "No Mac could take this job. Asha's MacBook: busy with a job."
    assert waits(helper) == {"event": "waiting", "reason": "no_mac", "why": why}
    helper.hears(there("Asha's MacBook", engine_url))
    train(making.result(), 1)
    second = create(helper)
    assert waits(helper)["why"].endswith("Asha's MacBook: has another run of yours.")
    del second


def test_a_model_too_big_for_every_mac_names_the_biggest_that_fits(start, engine_url):
    helper = start()
    helper.hears(there("Asha's MacBook", engine_url))
    making = helper.client().create_lora_training_client(base_model="Qwen/Qwen3-14B")
    with pytest.raises(tinker.RequestFailedError, match="online now is Qwen/Qwen3-4B-Instruct"):
        making.result()


def test_the_models_listed_are_those_that_fit_a_mac_online_now(start):
    helper = start()
    client = helper.client()
    with ThreadPoolExecutor() as side:
        asking = side.submit(client.get_server_capabilities)
        helper.hears(there("a", max_model_gb=1.5), there("b", max_model_gb=1.2))
        listed = asking.result(10).supported_models
    names = [m.model_name for m in listed]
    assert names == ["Qwen/Qwen2.5-0.5B-Instruct", "Qwen/Qwen3-0.6B"]


def test_stopped_while_waiting_for_a_mac(start, engine_url):
    helper = start()
    making = create(helper)
    helper.send(cmd="stop", id=helper.next("run")["id"])
    helper.hears(there("Asha's MacBook", engine_url))  # one has just come
    with pytest.raises(tinker.RequestFailedError, match="You stopped this run"):
        making.result()
    assert helper.next("progress")["progress"]["event"] == "cancelled"
    assert not busy(engine_url)


def test_quit_while_waiting_for_a_mac(start):
    helper = start()
    create(helper)
    helper.next("run")
    helper.quit()


def test_a_new_key_ends_the_old_one(start):
    helper = start()
    healthz = f"{helper.url}/api/v1/healthz"
    assert httpx.get(healthz, headers={"X-API-Key": TOKEN}).status_code == 200
    helper.send(cmd="key", key="tml-postlab-another-0123456789")
    helper.send(cmd="stop", id="nothing")
    new = {"X-API-Key": "tml-postlab-another-0123456789"}
    while httpx.get(healthz, headers=new).status_code != 200:
        pass
    assert httpx.get(healthz, headers={"X-API-Key": TOKEN}).status_code == 401


def test_a_bad_command_changes_nothing_and_shows_no_key(start):
    helper = start()
    helper.send(cmd="macs", macs="x", key=KEY)
    helper.quit()
    said = helper.proc.stderr.read()
    assert "bad command" in said and KEY not in said


def test_the_port_is_taken(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as other:
        port = other.getsockname()[1]
        helper = Helper(tmp_path / "jobs", "--port", str(port))
        assert helper.proc.wait(20) == 1
        assert f"Port {port} is already in use" in helper.proc.stderr.read()


def test_two_macs_and_the_first_says_no(start, tmp_path, engine_url):
    """It's busy since a moment ago, and the app doesn't know yet."""
    with serve_engine(tmp_path / "other") as other:
        body = {"base_model": BASE, "rank": 4}
        headers = {"Authorization": f"Bearer {KEY}"}
        httpx.post(f"{engine_url}/v1/sessions", json=body, headers=headers).raise_for_status()
        helper = start()
        helper.hears(there("Asha's MacBook", engine_url), there("Ravi's iMac", other))
        train(create(helper).result(), 1)
        about = json.loads(next(helper.jobs.glob("*/job.json")).read_text())
        assert about["host_name"] == "Ravi's iMac"
