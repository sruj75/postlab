"""Whose run it is: for anybody else, a session and what it saved don't exist."""

import json
import struct
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from postlab import __version__
from postlab.engine import turns
from postlab.engine.app import create_app
from postlab.tunnel.people import People

from .conftest import tiny_factory
from .test_guards import api_routes

KEY = "test-key-0123456789"
WIRE = Path(__file__).resolve().parents[3] / "spec" / "fixtures" / "wire"
CREATE = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4, "seed": 1}
FB = json.loads((WIRE / "forward_backward_request.json").read_text())
PORTS = {"rahul": 1001, "priya": 1002}
SAMPLE = {
    "prompt": {"chunks": [{"type": "encoded_text", "tokens": [1, 2]}]},
    "sampling_params": {"max_tokens": 2},
}
ANSWERS = {"asks": [{"prompt": [1, 2], "sampling_params": {"max_tokens": 2}}]}


class Mac:
    """One engine, with a client for each person and one for this Mac's own programs."""

    def __init__(self, root, factory=None):
        self.people = People()
        self.app = create_app(KEY, factory or tiny_factory(), sessions_dir=root, people=self.people)
        self.here = TestClient(self.app, headers={"Authorization": f"Bearer {KEY}"})
        for person, port in PORTS.items():
            self.people.calls_from(port, f"mac of {person}")
            setattr(self, person, TestClient(self.app, client=("127.0.0.1", port)))

    def connect(self, *who):
        macs = {f"mac of {w}": w for w in who}
        assert self.here.put("/v1/people", json={"macs": macs}).status_code == 200


@pytest.fixture
def mac(tmp_path):
    mac = Mac(tmp_path)
    mac.connect("rahul", "priya")
    return mac


def start(client):
    return client.post("/v1/sessions", json=CREATE).json()["session_id"]


def code(r):
    return r.status_code, r.json()["error"]["code"]


def calls(sid, saved, adapter, coming):
    """Every call of the engine's about one session or something it saved."""
    s = f"/v1/sessions/{sid}"
    return {
        ("POST", "/v1/sessions/{session_id}/forward"): (f"{s}/forward", {"json": FB}),
        ("POST", "/v1/sessions/{session_id}/forward_backward"): (
            f"{s}/forward_backward",
            {"json": FB},
        ),
        ("POST", "/v1/sessions/{session_id}/optim_step"): (f"{s}/optim_step", {"json": {}}),
        ("POST", "/v1/sessions/{session_id}/save_state"): (
            f"{s}/save_state",
            {"json": {"name": "x"}},
        ),
        ("POST", "/v1/sessions/{session_id}/save_weights_for_sampler"): (
            f"{s}/save_weights_for_sampler",
            {"json": {"name": "x"}},
        ),
        ("GET", "/v1/weights/archive"): ("/v1/weights/archive", {"params": {"path": adapter}}),
        ("POST", "/v1/sessions/from_state"): ("/v1/sessions/from_state", {"json": {"path": saved}}),
        ("GET", "/v1/states"): ("/v1/states", {"params": {"path": saved}}),
        ("GET", "/v1/states/file"): (
            "/v1/states/file",
            {"params": {"path": saved, "name": "adapter_model.safetensors"}},
        ),
        ("DELETE", "/v1/states"): ("/v1/states", {"params": {"path": saved}}),
        ("PUT", "/v1/states/piece"): (
            "/v1/states/piece",
            {"params": {"path": coming, "name": "adapter_config.json", "offset": 0}},
        ),
        ("POST", "/v1/states/done"): ("/v1/states/done", {"params": {"path": coming}}),
        ("POST", "/v1/sample"): ("/v1/sample", {"json": SAMPLE | {"model_path": adapter}}),
        ("POST", "/v1/answers"): ("/v1/answers", {"json": ANSWERS | {"model_path": adapter}}),
        ("DELETE", "/v1/sessions/{session_id}/answers/{name}"): (f"{s}/answers/g1", {}),
        ("POST", "/v1/sessions/{session_id}/stays"): (f"{s}/stays", {}),
        ("POST", "/v1/sessions/{session_id}/part"): (
            f"{s}/part",
            {"json": {"group": "g", "layers": [0, 2], **FB}},
        ),
        ("POST", "/v1/sessions/{session_id}/settle"): (f"{s}/settle", {"json": {"groups": {}}}),
        ("PUT", "/v1/sessions/{session_id}/team"): (f"{s}/team", {"json": {"macs": ["ab"]}}),
        ("POST", "/v1/sessions/{session_id}/reach"): (f"{s}/reach", {"json": {"to": []}}),
        ("PUT", "/v1/sessions/{session_id}/mail/{name}"): (f"{s}/mail/x", {"content": b"x"}),
        ("POST", "/v1/sessions/{session_id}/start_over"): (f"{s}/start_over", {}),
        ("POST", "/v1/sessions/{session_id}/add_up"): (
            f"{s}/add_up",
            {"json": {"name": "s", "rings": []}},
        ),
        ("POST", "/v1/sessions/{session_id}/copy"): (
            f"{s}/copy",
            {"json": {"name": "c", "layers": [0, 2]}},
        ),
        ("DELETE", "/v1/sessions/{session_id}"): (s, {}),
    }


ABOUT_NO_SESSION = {
    ("GET", "/v1/health"),
    ("GET", "/v1/info"),
    ("PUT", "/v1/people"),
    ("PUT", "/v1/offer"),
    ("POST", "/v1/sessions"),
    ("POST", "/v1/states"),
    ("POST", "/v1/measure"),
    ("PUT", "/v1/hold"),
    ("DELETE", "/v1/hold"),
}


def test_for_another_person_nothing_of_it_exists(mac):
    sid = start(mac.rahul)
    saved = mac.rahul.post(f"/v1/sessions/{sid}/save_state", json={"name": "a"}).json()["path"]
    adapter = mac.rahul.post(
        f"/v1/sessions/{sid}/save_weights_for_sampler", json={"name": "b"}
    ).json()["path"]
    about = mac.rahul.get("/v1/states", params={"path": saved}).json()
    coming = mac.rahul.post("/v1/states", json=about).json()["path"]
    all_calls = calls(sid, saved, adapter, coming)
    has = {(m, r.path) for r in api_routes(mac.app.routes) for m in r.methods}
    assert has == set(all_calls) | ABOUT_NO_SESSION, "a new call needs an owner check"
    for (method, _), (url, how) in all_calls.items():
        got = mac.priya.request(method, url, **how)
        assert code(got) == (404, "session_not_found"), url
    ended = mac.priya.delete(f"/v1/sessions/{sid}", params={"keep_saved": True})
    assert code(ended) == (404, "session_not_found")
    base = SAMPLE | {"base_model": CREATE["base_model"]}
    assert code(mac.priya.post("/v1/sample", json=base)) == (404, "session_not_found")
    base = ANSWERS | {"base_model": CREATE["base_model"]}
    assert code(mac.priya.post("/v1/answers", json=base)) == (404, "session_not_found")
    del all_calls["POST", "/v1/sessions/from_state"]  # it would start another session
    del all_calls["POST", "/v1/states/done"]  # nothing of it came
    for (method, _), (url, how) in all_calls.items():
        assert mac.rahul.request(method, url, **how).status_code == 200, url


def test_a_known_saved_state_isnt_shared_when_both_have_a_run(mac):
    """Priya's own model is loaded, so only the path's owner is left to stop them."""
    sid = start(mac.rahul)
    adapter = mac.rahul.post(
        f"/v1/sessions/{sid}/save_weights_for_sampler", json={"name": "b"}
    ).json()["path"]
    mac.rahul.delete(f"/v1/sessions/{sid}", params={"keep_saved": True})
    start(mac.priya)
    got = mac.priya.post("/v1/sample", json=SAMPLE | {"model_path": adapter})
    assert code(got) == (404, "session_not_found")


def test_the_same_idempotency_key_gives_nobody_another_persons_answer(mac):
    same = {"Idempotency-Key": "1"}
    sid = mac.rahul.post("/v1/sessions", json=CREATE, headers=same).json()["session_id"]
    got = mac.priya.post("/v1/sessions", json=CREATE, headers=same)
    assert code(got) == (409, "busy") and sid not in got.text


def test_info_says_the_version_and_whether_its_your_run(mac):
    assert mac.rahul.get("/v1/info").json()["version"] == __version__
    assert mac.rahul.get("/v1/info").json()["yours"] is False
    start(mac.rahul)
    told = {who: getattr(mac, who).get("/v1/info").json() for who in ("rahul", "priya", "here")}
    assert all(t["busy"] for t in told.values())
    assert {who: t["yours"] for who, t in told.items()} == dict(rahul=True, priya=False, here=False)
    assert "rahul" not in json.dumps([told["priya"], told["here"]])  # nor whose it is instead


def test_only_this_mac_says_who_is_connected_or_stops_a_job(mac):
    sid = start(mac.rahul)
    assert mac.rahul.put("/v1/people", json={"macs": {}}).status_code == 404
    reason = {"reason": "on_battery"}
    assert mac.rahul.delete(f"/v1/sessions/{sid}", params=reason).status_code == 422
    assert mac.here.delete(f"/v1/sessions/{sid}", params={"reason": "stopped_by_host"}).is_success
    assert code(mac.rahul.post(f"/v1/sessions/{sid}/optim_step", json={})) == (
        410,
        "stopped_by_host",
    )
    assert code(mac.priya.post(f"/v1/sessions/{sid}/optim_step", json={}))[0] == 404


def test_the_app_is_told_whose_run_it_is(mac, capsys):
    for who in ("rahul", "here"):
        sid = start(getattr(mac, who))
        said = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        started = next(line for line in said if line["event"] == "session_started")
        assert started["owner"] == (who if who == "rahul" else None)
        mac.here.delete(f"/v1/sessions/{sid}")


def test_a_call_from_nobody_we_know_needs_the_key(mac):
    unknown = TestClient(mac.app, client=("127.0.0.1", 1003), headers={"X-Person": "rahul"})
    assert unknown.get("/v1/info").status_code == 401


def test_without_connections_there_is_nobody_to_name(tmp_path):
    here = TestClient(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    r = here.put("/v1/people", json={"macs": {}}, headers={"Authorization": f"Bearer {KEY}"})
    assert r.status_code == 404


def test_disconnecting_stops_their_run_and_deletes_only_their_data(tmp_path):
    mac = Mac(tmp_path)
    mac.connect("rahul", "priya")
    kept = start(mac.priya)
    mac.priya.delete(f"/v1/sessions/{kept}", params={"keep_saved": True})
    own = start(mac.here)
    mac.here.delete(f"/v1/sessions/{own}", params={"keep_saved": True})
    old = start(mac.rahul)
    mac.rahul.delete(f"/v1/sessions/{old}", params={"keep_saved": True})
    start(mac.rahul)
    mac.connect("priya")
    mac.priya.post(f"/v1/sessions/{kept}/optim_step", json={})  # waits behind the deleting
    assert {d.name for d in tmp_path.iterdir()} == {kept, own}
    assert not mac.here.get("/v1/info").json()["busy"]


def test_someone_removed_while_their_model_loads_gets_no_run(tmp_path):
    loading, go = threading.Event(), threading.Event()

    def slow(base_model):
        loading.set()
        go.wait(10)
        return tiny_factory()(base_model)

    mac = Mac(tmp_path, slow)
    with mac.here:  # one event loop for all, as in the real server
        mac.connect("rahul", "priya")
        mac.rahul.portal = mac.here.portal
        thread = threading.Thread(target=start, args=(mac.rahul,))
        thread.start()
        assert loading.wait(10)
        mac.connect("priya")
        go.set()
        thread.join(20)
        mac.here.delete("/v1/sessions/s_000000000000")  # waits behind it all
        assert not mac.here.get("/v1/info").json()["busy"]
        assert list(tmp_path.iterdir()) == []


def test_runs_belong_to_the_same_person_after_a_restart(tmp_path):
    first = Mac(tmp_path)
    first.connect("rahul", "priya")
    sid = start(first.rahul)
    path = first.rahul.post(f"/v1/sessions/{sid}/save_state", json={"name": "a"}).json()["path"]
    again = Mac(tmp_path)
    again.connect("rahul", "priya")
    ask = {"json": {"path": path}}
    assert code(again.priya.post("/v1/sessions/from_state", **ask)) == (404, "session_not_found")
    assert again.rahul.post("/v1/sessions/from_state", **ask).is_success


def test_a_run_from_before_there_were_owners_is_nobodys(tmp_path):
    mac = Mac(tmp_path)
    mac.connect("rahul")
    sid = start(mac.here)
    (tmp_path / sid / "owner").unlink()
    assert code(mac.rahul.post(f"/v1/sessions/{sid}/optim_step", json={}))[0] == 404
    assert mac.here.post(f"/v1/sessions/{sid}/forward", json=FB).is_success


def test_examples_are_in_no_file_and_no_log_of_the_hosts(tmp_path, monkeypatch, capfd):
    """A marked example, through everything a run does with it, also what's refused."""
    mark = [37, 11, 53, 29, 47, 13, 59]
    written = [", ".join(map(str, mark)), ",".join(map(str, mark)), " ".join(map(str, mark))]
    forms = [w.encode() for w in written]
    forms += [struct.pack(f"<{len(mark)}{kind}", *mark) for kind in "bhiqf"]
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    for name in ("temp", "sessions"):
        (tmp_path / name).mkdir()
    mac = Mac(tmp_path / "sessions")
    mac.connect("rahul")
    s = f"/v1/sessions/{start(mac.rahul)}"
    example = json.loads(json.dumps(FB["data"][0]))
    example["model_input"]["chunks"] = [{"type": "encoded_text", "tokens": mark}]
    example["loss_fn_inputs"] = {"target_tokens": mark, "weights": [1.0] * len(mark)}
    body = FB | {"data": [example]}
    for _ in range(2):
        assert mac.rahul.post(f"{s}/forward_backward", json=body).is_success
        assert mac.rahul.post(f"{s}/optim_step", json={}).is_success
    assert mac.rahul.post(f"{s}/forward", json=body).is_success
    for save in ("save_state", "save_weights_for_sampler"):
        path = mac.rahul.post(f"{s}/{save}", json={"name": "a"}).json()["path"]
    ask = SAMPLE | {"prompt": {"chunks": example["model_input"]["chunks"]}, "model_path": path}
    assert mac.rahul.post("/v1/sample", json=ask).is_success
    assert mac.rahul.post(f"{s}/forward_backward", json=body | {"mark": mark}).status_code == 422
    out = capfd.readouterr()
    files = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(files) > 5 and "train_step" in out.out
    for where, data in [(f, f.read_bytes()) for f in files] + [
        ("log", (out.out + out.err).encode())
    ]:
        assert not [form for form in forms if form in data], where


def test_a_freed_mac_goes_to_whoever_used_it_least(mac, monkeypatch):
    monkeypatch.setattr(turns, "LISTENS_S", 0.5)
    mac.rahul.delete(f"/v1/sessions/{start(mac.rahul)}")
    with ThreadPoolExecutor(2) as pool:
        rahul = pool.submit(mac.rahul.post, "/v1/sessions", json=CREATE)
        priya = pool.submit(mac.priya.post, "/v1/sessions", json=CREATE)
    assert priya.result().status_code == 200
    assert code(rahul.result()) == (409, "busy")


def test_a_mac_with_one_person_on_it_is_never_kept_waiting(mac):
    mac.connect("rahul")
    mac.rahul.delete(f"/v1/sessions/{start(mac.rahul)}")
    began = time.monotonic()
    start(mac.rahul)
    assert time.monotonic() - began < 1


def until(done):
    end = time.monotonic() + 10
    while not done():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


def offer(mac, available=True, room_gb=100.0):
    says = {"available": available, "room_gb": room_gb}
    assert mac.here.put("/v1/offer", json=says).status_code == 200


def test_the_owner_is_back(mac):
    """Whoever's run is there is told so, and nobody else gets in. The owner's own runs may."""
    sid = start(mac.rahul)
    saved = mac.rahul.post(f"/v1/sessions/{sid}/save_state", json={"name": "x"}).json()["path"]
    assert mac.rahul.put("/v1/offer", json={"available": True, "room_gb": 1}).status_code == 404
    offer(mac, available=False)
    until(lambda: mac.app.state.engine.session is None)
    here = f"/v1/sessions/{sid}/forward_backward"
    assert code(mac.rahul.post(here, json=FB)) == (503, "not_available")
    for ask in (
        lambda: mac.priya.post("/v1/sessions", json=CREATE),
        lambda: mac.priya.post("/v1/sessions", json={**CREATE, "helping": True}),
        lambda: mac.rahul.post("/v1/sessions/from_state", json={"path": saved}),
        lambda: mac.priya.post("/v1/measure"),
    ):
        assert code(ask()) == (503, "not_available")
    assert mac.priya.get("/v1/info").json()["available"] is False
    assert mac.here.get("/v1/info").json()["available"] is True
    own = start(mac.here)
    offer(mac, available=False)  # said again and again
    assert mac.here.post(f"/v1/sessions/{own}/forward_backward", json=FB).status_code == 200
    mac.here.delete(f"/v1/sessions/{own}")
    offer(mac)
    assert mac.rahul.post("/v1/sessions/from_state", json={"path": saved}).status_code == 200


def test_the_owner_is_back_while_a_model_loads(tmp_path):
    inner, back = tiny_factory(), []

    def factory(base_model):
        back and offer(mac, available=False)
        return inner(base_model)

    mac = Mac(tmp_path, factory)
    mac.connect("rahul")
    back.append(True)
    assert code(mac.rahul.post("/v1/sessions", json=CREATE)) == (503, "not_available")
    assert mac.app.state.engine.session is None and not mac.app.state.engine.loading


def test_others_get_what_is_free_and_the_owner_what_they_allow(mac):
    mac.app.state.engine.guards.model_bytes = lambda _: 2 * 2**30  # 3.5 GB with all it needs
    offer(mac, room_gb=3.0)
    status, why = code(mac.rahul.post("/v1/sessions", json=CREATE))
    assert (status, why) == (503, "not_available")
    start(mac.here)
