"""What was saved: found, copied, deleted, downloaded and brought in, with no Mac online."""

import json
import urllib.request
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np
import pyrage
import pytest
import tinker
from safetensors.numpy import load_file, save_file
from tinker import types as tt
from tinker.types import external_weights_upload as up

from postlab.gateway.api import create_app
from postlab.gateway.runs import NoMacNow, Runs

from ..conftest import EngineServer
from .conftest import BASE, TOKEN, until
from .test_saving import BATCH, PROMPT, train, trainer

GREEDY = tinker.SamplingParams(max_tokens=5, temperature=0)


@pytest.fixture(autouse=True)
def quiet():
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the SDK's own: experimental, or soon called otherwise
        yield


def rest(gateway):
    return tinker.RestClient(base_url=gateway.url, api_key=TOKEN)


def here(gateway, path):
    until(lambda: gateway.runs.saved[path].here)
    return path


def alone(gateway):
    """From now on no Mac is there."""

    async def nobody(*_):
        raise NoMacNow("Nobody is there.")

    gateway.runs.find_place = nobody


def paths(response):
    return [c.tinker_path for c in response.checkpoints]


def test_finding_what_was_saved(gateway):
    client = gateway.client(user_metadata={"team": "blue"}, project_id="p-1")
    tc = client.create_lora_training_client(
        base_model=BASE, rank=4, seed=1, user_metadata={"try": "1"}
    ).result()
    train(tc, 1)
    one = here(gateway, tc.save_state("one", user_metadata={"good": "yes"}).result().path)
    two = here(gateway, tc.save_weights_for_sampler("two", ttl_seconds=7200).result().path)
    r = rest(gateway)

    listed = r.list_user_checkpoints().result()
    assert paths(listed) == [two, one] and listed.cursor.total_count == 2
    assert paths(r.list_user_checkpoints(limit=1, offset=1).result()) == [one]
    assert paths(r.list_checkpoints(tc.model_id).result()) == [two, one]
    newest, first = listed.checkpoints
    assert (first.checkpoint_type, first.user_metadata) == ("training", {"good": "yes"})
    assert (first.expires_at, first.base_model, first.public) == (None, BASE, False)
    assert first.size_bytes > newest.size_bytes > 0  # Adam's memory is bigger
    left = newest.expires_at - datetime.now(UTC)
    assert timedelta(minutes=119) < left <= timedelta(hours=2)

    def search(**kw):
        return paths(r.search_checkpoints(tt.CheckpointSearchRequest(**kw)).result())

    assert search(user_metadata={"good": "yes"}) == [one]
    assert search(user_metadata={"good": "no"}) == [] == search(base_models=[])
    assert search(checkpoint_type="sampler", base_models=[BASE], project_ids=["p-1"]) == [two]
    assert search(project_ids=["p-2"]) == []
    page = r.search_checkpoints(tt.CheckpointSearchRequest(limit=1)).result()
    assert paths(page) == [two]
    page = r.search_checkpoints(
        tt.CheckpointSearchRequest(limit=1, cursor=page.next_cursor)
    ).result()
    assert paths(page) == [one] and page.next_cursor is None

    (run,) = r.list_training_runs().result().training_runs
    assert run.training_run_id == tc.model_id and run.user_metadata == {"try": "1"}
    assert run.last_checkpoint.tinker_path == one
    assert run.last_sampler_checkpoint.tinker_path == two
    assert r.list_training_runs(project_id="p-2").result().training_runs == []
    assert r.get_training_run_by_tinker_path(two).result().lora_rank == 4
    assert r.get_weights_info_by_tinker_path(one).result().base_model == BASE


def test_sessions(gateway):
    a = gateway.client(user_metadata={"n": "a"}, display_name="Red fox")
    b = gateway.client(user_metadata={"n": "b"})
    tc = a.create_lora_training_client(base_model=BASE, rank=4).result()
    train(tc, 2)
    a_id, b_id = a.holder.get_session_id(), b.holder.get_session_id()
    r = rest(gateway)
    assert r.list_sessions().result().sessions == [b_id, a_id]
    assert r.get_session(a_id).result().training_run_ids == [tc.model_id]

    def search(**kw):
        found = r.search_sessions(tt.SessionSearchRequest(**kw)).result().sessions
        return [s.session_id for s in found]

    assert search(display_name="fox red") == [a_id] == search(user_metadata={"n": "a"})
    assert search(session_id=b_id) == [b_id]
    active = [tt.ActiveSessionStatusQuery()]
    assert search(statuses=active) == [b_id, a_id]
    b.close("success").result()
    assert search(statuses=active) == [a_id]
    ended = [tt.ClientFinishedSessionStatusQuery(reasons=["success"])]
    assert search(statuses=ended) == [b_id]

    r.assign_session_project(a_id, "p-9").result()
    assert search(project_ids=["p-9"]) == [a_id]

    url = r.export_session_trace(a_id).result()
    with urllib.request.urlopen(url) as f:
        events = json.load(f)["traceEvents"]
    steps = [e for e in events if e["ph"] == "X" and e["name"] == "Training"]
    assert [e["args"]["step"] for e in steps] == [1, 2] and all(e["dur"] > 0 for e in steps)


def test_a_copy_outlives_what_it_was_made_of(gateway):
    tc = trainer(gateway)
    train(tc, 3)
    path = here(gateway, tc.save_state("three").result().path)
    copy = gateway.client(project_id="archive").copy_weights(path, ttl_seconds=3600).result()
    assert copy != path and copy.endswith("/weights/three")
    r = rest(gateway)
    r.delete_checkpoint_from_tinker_path(path).result()
    assert paths(r.list_user_checkpoints().result()) == [copy]
    with pytest.raises(tinker.BadRequestError, match="no saved state"):
        gateway.client().create_training_client_from_state(path).result()

    goes_on = train(tc, 2)
    again = gateway.client().create_training_client_from_state_with_optimizer(copy)
    assert train(again.result(), 2) == pytest.approx(goes_on, abs=1e-5)


def test_deleting_takes_the_files_too_here_and_there(gateway, tmp_path):
    tc = trainer(gateway)
    path = here(gateway, tc.save_state("a").result().path)
    folder = gateway.runs.saved[path].here
    there = list((tmp_path / "sessions").glob("*/weights/a"))
    assert folder.is_dir() and len(there) == 1
    rest(gateway).delete_checkpoint(tc.model_id, "weights/a").result()
    assert not folder.exists()
    until(lambda: not there[0].exists())
    assert tc.save_state("a").result().path == path  # its name is free again


def test_expiry(gateway):
    tc = trainer(gateway)
    path = here(gateway, tc.save_state("a", ttl_seconds=3600).result().path)
    r = rest(gateway)
    for wrong in (60, 10**10):
        with pytest.raises(tinker.BadRequestError, match="from 3600"):
            r.set_checkpoint_ttl_from_tinker_path(path, wrong).result()
    r.set_checkpoint_ttl_from_tinker_path(path, None).result()
    assert r.list_user_checkpoints().result().checkpoints[0].expires_at is None
    r.set_checkpoint_ttl_from_tinker_path(path, 3600).result()
    saved = gateway.runs.saved[path]
    folder = saved.here
    saved.expires = datetime.now(UTC)
    until(lambda: path not in gateway.runs.saved and not folder.exists())


def test_a_later_postlab_still_has_them_without_any_mac(gateway):
    tc = trainer(gateway, user_metadata={"try": "1"})
    train(tc, 2)
    kept = here(gateway, tc.save_state("kept", user_metadata={"a": "b"}).result().path)
    gone = here(gateway, tc.save_state("gone", ttl_seconds=3600).result().path)
    session = tc.holder.get_session_id()
    gateway.runs.saved[gone].expires = datetime.now(UTC)
    until(lambda: gone not in gateway.runs.saved)
    gateway.server.stop()

    async def nobody(*_):
        raise NoMacNow("Nobody is there.")

    later = Runs(nobody, gateway.jobs)
    server = EngineServer(app=create_app(lambda: TOKEN, later, gateway.rooms_gb))
    try:
        r = tinker.RestClient(base_url=server.url, api_key=TOKEN)
        (one,) = r.list_user_checkpoints().result().checkpoints
        assert (one.tinker_path, one.user_metadata) == (kept, {"a": "b"}) and one.size_bytes > 0
        assert r.get_training_run(tc.model_id).result().user_metadata == {"try": "1"}
        assert session in r.list_sessions().result().sessions
        found = r.search_sessions(tt.SessionSearchRequest(session_id=session)).result().sessions
        assert found[0].checkpoints_count == 1 and found[0].status is None
    finally:
        server.stop()


def fetch(r, path, folder):
    folder.mkdir()
    for name, url in r.get_external_weights_urls(path).result().urls.items():
        urllib.request.urlretrieve(url, folder / name)
    return folder


def test_an_adapter_for_other_programs_and_back(gateway, tmp_path):
    tc = trainer(gateway)
    train(tc, 4)
    path = tc.save_weights_external("mine").result().path
    assert path == f"tinker://{tc.model_id}/external_weights/mine"
    before = tc.forward(BATCH, "cross_entropy").result().metrics["loss:sum"]
    r = rest(gateway)
    folder = fetch(r, path, tmp_path / "out")
    assert {f.name for f in folder.iterdir()} == {
        "adapter_config.json",
        "adapter_model.safetensors",
    }
    config = json.loads((folder / "adapter_config.json").read_text())
    assert config["base_model_name_or_path"] == BASE and config["r"] == 4
    assert not list(gateway.runs.runs[tc.model_id].calls.folder.glob("external*"))

    lora = tt.LoraConfig(rank=4)
    began = r.external_weights_upload_start(BASE, lora).result()
    with pytest.raises(tinker.BadRequestError, match="hasn't been uploaded"):
        r.external_weights_upload_finish(began.upload_id).result()
    for name, url in began.urls.items():
        assert isinstance(url, up.UploadURL)
        url.upload(folder / name)
    brought = r.external_weights_upload_finish(began.upload_id).result().tinker_path
    assert r.external_weights_upload_finish(began.upload_id).result().tinker_path == brought
    again = gateway.client().create_training_client_from_state(brought).result()
    after = again.forward(BATCH, "cross_entropy").result().metrics["loss:sum"]
    assert after == pytest.approx(before, abs=1e-4)
    with pytest.raises(tinker.BadRequestError, match="no optimizer state"):
        gateway.client().create_training_client_from_state_with_optimizer(brought).result()


def test_only_whole_adapters_of_that_model_come_in(gateway, tmp_path):
    tc = trainer(gateway)
    r = rest(gateway)
    good = fetch(r, tc.save_weights_external("x").result().path, tmp_path / "good")

    def bring(change, rank=4):
        folder = tmp_path / "bad"
        folder.mkdir(exist_ok=True)
        for f in good.iterdir():
            (folder / f.name).write_bytes(f.read_bytes())
        change(folder)
        began = r.external_weights_upload_start(BASE, tt.LoraConfig(rank=rank)).result()
        for name, url in began.urls.items():
            url.upload(folder / name)
        r.external_weights_upload_finish(began.upload_id).result()

    def other_model(folder):
        config = json.loads((folder / "adapter_config.json").read_text())
        config["base_model_name_or_path"] = "someone/else"
        (folder / "adapter_config.json").write_text(json.dumps(config))

    def not_an_adapter(folder):
        save_file({"weight": np.zeros((4, 4))}, folder / "adapter_model.safetensors")

    def nonsense(folder):
        (folder / "adapter_model.safetensors").write_bytes(b"\x80\x04 a pickle, perhaps")

    for change, rank, why in (
        (other_model, 4, "someone/else"),
        (not_an_adapter, 4, "isn't part of an adapter"),
        (nonsense, 4, "only adapters in JSON and safetensors"),
        (lambda _: None, 8, "rank 4, not 8"),
    ):
        with pytest.raises(tinker.BadRequestError, match=why):
            bring(change, rank)


def test_downloading_needs_no_mac(gateway, tmp_path):
    """As the SDK's command line and the cookbook do it: they load the state into a new run."""
    tc = trainer(gateway)
    train(tc, 2)
    path = here(gateway, tc.save_state("a").result().path)
    alone(gateway)
    r = rest(gateway)
    client = gateway.client()
    made = client.create_training_client_from_state(
        path, user_metadata={"created_by": "tinker_cookbook.weights.download"}
    ).result()
    key = pyrage.x25519.Identity.generate()
    export = made.save_weights_external(
        "download", ttl_seconds=3600, age_encryption_recipients=[str(key.to_public())]
    )
    export = export.result().path
    folder = fetch(r, export, tmp_path / "out")
    assert {f.name for f in folder.iterdir()} == {
        "adapter_config.json.age",
        "adapter_model.safetensors.age",
    }
    opened = tmp_path / "opened.safetensors"
    pyrage.decrypt_file(str(folder / "adapter_model.safetensors.age"), str(opened), [key])
    mine = load_file(gateway.runs.saved[path].here / "adapter_model.safetensors")
    assert all((mine[k] == v).all() for k, v in load_file(opened).items())
    r.delete_checkpoint_from_tinker_path(export).result()
    assert paths(r.list_user_checkpoints().result()) == [path]
    assert made.model_id not in [
        t.training_run_id for t in r.list_training_runs().result().training_runs
    ]
    with pytest.raises(tinker.RequestFailedError, match="isn't a key"):
        made.save_weights_external("b", age_encryption_recipients=["age1nonsense"]).result()


def test_addresses_of_files(gateway, tmp_path):
    """They need no key, so nobody can guess or change one."""
    tc = trainer(gateway)
    r = rest(gateway)
    path = tc.save_weights_external("x").result().path
    url = r.get_external_weights_urls(path).result().urls["adapter_config.json"]
    assert httpx.get(url).status_code == 200
    assert httpx.get(url, headers={"origin": "https://example.com"}).status_code == 403
    assert httpx.put(url, content=b"x").status_code == 400
    assert httpx.get(url.replace("adapter_config.json", "about.json")).status_code == 400
    expires = url.split("/files/")[1].partition("/")[0]
    later = url.replace(f"/{expires}/", f"/{int(expires) + 1}/")
    assert httpx.get(later).status_code == 400
    assert httpx.get(f"{gateway.url}/files/1/x/state/../../x").status_code in (400, 401)


def test_what_there_is_not_is_said(gateway):
    tc = trainer(gateway)
    path = here(gateway, tc.save_state("a").result().path)
    r, admin = rest(gateway), tinker.AdminClient(base_url=gateway.url, api_key=TOKEN)
    for ask, why in (
        (lambda: r.publish_checkpoint_from_tinker_path(path), "doesn't publish"),
        (lambda: r.unpublish_checkpoint_from_tinker_path(path), "doesn't publish"),
        (lambda: admin.get_billing_usage("2026-12-01T00:00Z", "2026-12-02T00:00Z"), "billed"),
        (lambda: admin.get_audit_log(), "audit log"),
    ):
        with pytest.raises(tinker.BadRequestError, match=why):
            ask().result()
    with pytest.raises(RuntimeError, match="whoami"):
        r.whoami().result()
    (room,) = admin.get_current_checkpoint_storage_usage().result().data
    assert room.checkpoint_count == 1 and room.size_bytes > 0


def test_what_was_deleted_can_no_longer_be_asked(gateway):
    tc = trainer(gateway)
    train(tc, 1)
    path = here(gateway, tc.save_weights_for_sampler("a").result().path)
    sampler = gateway.client().create_sampling_client(model_path=path)
    assert sampler.sample(PROMPT, 1, GREEDY).result()
    rest(gateway).delete_checkpoint_from_tinker_path(path).result()
    with pytest.raises(tinker.RequestFailedError, match="No Mac has"):
        sampler.compute_logprobs(PROMPT).result()
