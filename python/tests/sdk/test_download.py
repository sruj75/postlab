"""Adapter downloads continue where they stopped (SPEC-network): over a slow relay a drop used
to cost the whole job, because the retry budget counted from the start of the request."""

import hashlib
import time

import httpx
import pytest

from postlab import _client
from postlab import _types as types
from postlab.engine.app import create_app

from ..conftest import KEY, serve_engine
from ..engine.conftest import datum, tiny_factory

BASE = "unsloth/tiny-bnb-4bit"
AUTH = {"Authorization": f"Bearer {KEY}"}


class Cutting:
    """ASGI wrapper: ``cuts[i]`` is how many body bytes the i-th archive request gets before the
    connection dies; later requests run to the end. Records the ranges asked for."""

    def __init__(self, app, cuts=(), pause_s=0.0):
        self.app, self.cuts, self.pause_s = app, list(cuts), pause_s
        self.ranges: list[str | None] = []
        self.sent = 0
        self.before_request = lambda n: None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith("/archive"):
            return await self.app(scope, receive, send)
        n = len(self.ranges)
        self.before_request(n)
        self.ranges.append(dict(scope["headers"]).get(b"range", b"").decode() or None)
        left = self.cuts[n] if n < len(self.cuts) else None

        async def cut(message):
            nonlocal left
            if message["type"] == "http.response.body":
                body = message.get("body", b"")
                if left is not None:
                    part = body[:left]
                    left -= len(part)
                    if part:
                        self.sent += len(part)
                        await send({**message, "body": part, "more_body": True})
                    if left <= 0:
                        time.sleep(self.pause_s)
                        raise ConnectionError("cut")  # uvicorn drops the connection
                    return None
                self.sent += len(body)
            await send(message)

        return await self.app(scope, receive, cut)


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    monkeypatch.setattr(_client, "RETRY_BACKOFF_S", (0.02,))


@pytest.fixture
def served(tmp_path):
    cutting = Cutting(create_app(KEY, tiny_factory(), sessions_dir=tmp_path / "s"))
    with serve_engine(app=cutting) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
        path = tc.save_weights_for_sampler("final").result().path
        whole = httpx.get(f"{url}/v1/weights/archive", params={"path": path}, headers=AUTH).content
        cutting.ranges.clear()
        cutting.sent = 0
        yield cutting, service, tc, path, whole


def get(service, path, **kw):
    return service._http.get_bytes("/v1/weights/archive", params={"path": path}, **kw)


def test_the_archive_is_the_same_bytes_every_time(served, monkeypatch):
    _, service, _, path, whole = served
    later = time.time() + 1000
    monkeypatch.setattr(time, "time", lambda: later)
    assert get(service, path) == whole


def test_a_download_cut_three_times_continues_and_fetches_nothing_twice(served):
    cutting, service, _, path, whole = served
    cutting.cuts = [1000, 500, 2000]
    got = get(service, path)
    assert hashlib.sha256(got).digest() == hashlib.sha256(whole).digest()
    assert cutting.ranges == [None, "bytes=1000-", "bytes=1500-", "bytes=3500-"]
    assert cutting.sent == len(whole)


def test_the_budget_starts_again_whenever_bytes_arrive(served, monkeypatch):
    cutting, service, _, path, whole = served
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 0.4)
    cutting.cuts, cutting.pause_s = [500] * 6, 0.15  # 0.9 s in all, never 0.4 s without bytes
    assert get(service, path) == whole


def test_no_bytes_for_the_whole_budget_still_fails(served, monkeypatch):
    cutting, service, _, path, _ = served
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 0.4)
    cutting.cuts = [500] + [0] * 1000
    began = time.monotonic()
    with pytest.raises(_client.APIError) as e:
        get(service, path)
    assert e.value.code == "unavailable" and time.monotonic() - began < 2


def test_a_checkpoint_saved_again_in_between_starts_over(served):
    cutting, service, tc, path, whole = served
    cutting.cuts = [1000]
    seen = []

    def replace_once(done, total):
        seen.append(done)
        if len(seen) == 1:  # the first bytes are here and the connection is about to die
            tc.forward_backward([datum([1, 5, 9, 13], 1)], "cross_entropy")
            tc.optim_step(types.AdamParams(learning_rate=1e-2))
            tc.save_weights_for_sampler("final").result()

    got = get(service, path, on_progress=replace_once)
    assert cutting.ranges == [None, "bytes=1000-"]
    assert got == get(service, path) != whole


def test_progress_is_reported_up_to_the_total(served):
    cutting, service, _, path, whole = served
    cutting.cuts = [1000]
    seen = []
    get(service, path, on_progress=lambda done, total: seen.append((done, total)))
    assert seen[-1] == (len(whole), len(whole))
    assert [d for d, _ in seen] == sorted(d for d, _ in seen)
    assert {t for _, t in seen} == {len(whole)}


def test_errors_from_the_host_are_not_retried(served):
    cutting, service, _, path, _ = served
    with pytest.raises(_client.APIError) as e:
        get(service, path.replace("final", "nope"))
    assert e.value.code == "checkpoint_not_found" and len(cutting.ranges) == 1


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Range": "bytes=10-"}, 206),
        ({"Range": "bytes=10-", "If-Range": '"something else"'}, 200),
        ({"Range": "bytes=10-20"}, 200),  # only "from here to the end" is supported
        ({"Range": "lines=1-"}, 200),
        ({"Range": "bytes=999999999-"}, 416),
    ],
)
def test_ranges_over_http(served, headers, status):
    _, service, _, path, whole = served
    r = httpx.get(
        f"{service.base_url}/v1/weights/archive", params={"path": path}, headers=AUTH | headers
    )
    assert r.status_code == status
    if status == 206:
        assert r.content == whole[10:]
        assert r.headers["content-range"] == f"bytes 10-{len(whole) - 1}/{len(whole)}"
    if status == 200:
        assert r.content == whole


def test_a_long_download_counts_as_using_the_session(tmp_path, monkeypatch):
    """Through a relay it can take longer than the 30 minutes after which an idle host unloads."""
    monkeypatch.setattr("postlab.engine.app.ARCHIVE_CHUNK", 1000)
    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path / "s")
    session = None

    async def long_ago_by_the_first_byte(scope, receive, send):
        async def forget(message):
            if session and message["type"] == "http.response.start":
                session.last_used = 0.0
            await send(message)

        return await app(scope, receive, forget)

    with serve_engine(app=long_ago_by_the_first_byte) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        tc = service.create_lora_training_client(base_model=BASE, rank=4)
        path = tc.save_weights_for_sampler("final").result().path
        session = app.state.engine.session
        get(service, path)
        assert session.last_used > 0
