"""SDK retries: dropped connections and 5xx are retried with the same Idempotency-Key."""

import contextlib
import socket
import threading
import time

import httpx
import pytest

from postlab import _client
from postlab import _types as types
from postlab.engine.app import create_app

from ..conftest import KEY, serve_engine
from ..engine.conftest import datum, tiny_factory

BASE = "unsloth/tiny-bnb-4bit"
BATCH = [datum([1, 5, 9, 13, 17], 2)]


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    monkeypatch.setattr(_client, "RETRY_BACKOFF_S", (0.05, 0.1, 0.2))


class DroppingProxy:
    """Forwards TCP to the engine. The first ``drops`` connections deliver the request but
    are closed as soon as the response starts, so the client never sees it."""

    def __init__(self, upstream_port: int, drops: int):
        self.upstream_port, self.drops, self.connections = upstream_port, drops, 0
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            client, _ = self.sock.accept()
            self.connections += 1
            drop = self.connections <= self.drops
            threading.Thread(target=self._handle, args=(client, drop), daemon=True).start()

    @staticmethod
    def _pump(src, dst):
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)

    def _handle(self, client, drop):
        upstream = socket.create_connection(("127.0.0.1", self.upstream_port))
        threading.Thread(target=self._pump, args=(client, upstream), daemon=True).start()
        if drop:
            upstream.recv(1)  # the engine has finished the call and is answering
            client.close()
            upstream.close()
        else:
            self._pump(upstream, client)


class Flaky:
    """ASGI wrapper: answers the first ``fail`` requests with ``status``; records every key."""

    def __init__(self, app, fail=0, status=503, code="flaky"):
        self.app, self.fail, self.status, self.code = app, fail, status, code
        self.keys: list[str | None] = []

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        self.keys.append(headers.get(b"idempotency-key", b"").decode() or None)
        if len(self.keys) <= self.fail:
            body = b'{"error":{"code":"%s","message":"try again"}}' % self.code.encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": self.status,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            return await send({"type": "http.response.body", "body": body})
        return await self.app(scope, receive, send)


def test_dropped_connections_apply_gradients_exactly_once(tmp_path):
    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path / "s")
    with serve_engine(app=app) as url:
        port = int(url.rsplit(":", 1)[1])
        tc = _client.ServiceClient(base_url=url, api_key=KEY).create_lora_training_client(
            base_model=BASE, rank=4, seed=1
        )
        engine = app.state.engine
        proxy = DroppingProxy(port, drops=2)
        via_proxy = _client.ServiceClient(base_url=proxy.url, api_key=KEY)._http
        tc_proxy = _client.TrainingClient(via_proxy, tc.session_id, BASE, tc.model_info)

        loss = tc_proxy.forward_backward(BATCH, "cross_entropy").result()
        assert proxy.connections == 3
        once = [grad.clone() for grad in engine.session.grads]
        reference = engine.session.forward_backward(BATCH)  # what one call adds
        assert reference.metrics == loss.metrics
        doubled = engine.session.grads
        assert all((b == 2 * a).all() for a, b in zip(once, doubled, strict=True))

        proxy.drops, proxy.connections = 5, 3  # drop the next 2 connections again
        tc_proxy.optim_step(types.AdamParams(learning_rate=1e-2)).result()
        steps = {s["step"].item() for s in engine.session.optimizer.state.values()}
        assert steps == {1}


def test_5xx_is_retried_with_the_same_key(tmp_path):
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path), fail=2, status=503)
    with serve_engine(app=flaky) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        tc = service.create_lora_training_client(base_model=BASE, rank=4)
        assert len(flaky.keys) == 3 and len(set(flaky.keys)) == 1 and flaky.keys[0]
        tc.forward_backward(BATCH, "cross_entropy").result()
        assert len(flaky.keys) == 4 and flaky.keys[3] != flaky.keys[0]  # new call, new key


@pytest.mark.parametrize("status", [507, 401, 404, 409, 422])
def test_4xx_and_507_are_not_retried(tmp_path, status):
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path), fail=1, status=status)
    with serve_engine(app=flaky) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        with pytest.raises(_client.APIError) as e:
            service.create_lora_training_client(base_model=BASE, rank=4)
        assert e.value.status == status and e.value.code == "flaky"
        assert len(flaky.keys) == 1


@pytest.mark.parametrize("code", ["on_battery", "low_battery"])
def test_503_battery_is_not_retried(tmp_path, code):
    """The host refuses on purpose (SPEC-progress: never resumed), so retrying only delays the
    renter's error by the whole retry budget."""
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path), fail=1, code=code)
    with serve_engine(app=flaky) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        with pytest.raises(_client.APIError) as e:
            service.create_lora_training_client(base_model=BASE, rank=4)
        assert e.value.status == 503 and e.value.code == code
        assert len(flaky.keys) == 1


def test_a_session_stopped_on_battery_fails_on_the_first_call(tmp_path, monkeypatch):
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 30.0)
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    with serve_engine(app=flaky) as url:
        tc = _client.ServiceClient(base_url=url, api_key=KEY).create_lora_training_client(
            base_model=BASE, rank=4
        )
        sid = tc.session_id
        r = httpx.delete(
            f"{url}/v1/sessions/{sid}",
            params={"reason": "on_battery"},
            headers={"Authorization": f"Bearer {KEY}"},
        )
        assert r.status_code == 200, r.text
        calls, started = len(flaky.keys), time.monotonic()
        with pytest.raises(_client.APIError) as e:
            tc.forward_backward(BATCH, "cross_entropy").result()
        assert e.value.code == "on_battery"
        assert len(flaky.keys) == calls + 1 and time.monotonic() - started < 5


def test_real_4xx_from_the_engine_is_not_retried(tmp_path):
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    with serve_engine(app=flaky) as url:
        tc = _client.ServiceClient(base_url=url, api_key=KEY).create_lora_training_client(
            base_model=BASE, rank=4
        )
        with pytest.raises(_client.APIError) as e:
            tc.optim_step().result()  # no gradients: 422
        assert e.value.code == "invalid_request" and len(flaky.keys) == 2


def test_a_connection_that_hung_before_it_broke_still_gets_its_retries(tmp_path, monkeypatch):
    """The network goes quiet mid-step: the connection only breaks once iroh gives up on it, 30 s
    later. That time mustn't come off the retries."""
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 0.5)
    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path)
    with serve_engine(app=app) as url:
        http = _client.ServiceClient(base_url=url, api_key=KEY)._http
        request, calls = http._client.request, []

        def hangs_first(*args, **kwargs):
            calls.append(kwargs["headers"]["Idempotency-Key"])
            if len(calls) == 1:
                time.sleep(0.8)  # longer than the retries last
                raise httpx.RemoteProtocolError("cut off")
            return request(*args, **kwargs)

        monkeypatch.setattr(http._client, "request", hangs_first)
        assert http.get("/v1/info", types.InfoResponse).busy is False
        assert len(calls) == 2 and calls[0] == calls[1]


def test_host_down_too_long_is_unavailable(monkeypatch):
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 1.0)
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    port = dead.getsockname()[1]
    dead.close()  # nothing listens here
    service = _client.ServiceClient(base_url=f"http://127.0.0.1:{port}", api_key=KEY)
    start = time.monotonic()
    with pytest.raises(_client.APIError) as e:
        service.create_lora_training_client(base_model=BASE)
    elapsed = time.monotonic() - start
    assert e.value.code == "unavailable"
    assert 1.0 <= elapsed < 2.0


def test_5xx_until_the_budget_ends_raises_the_last_error(tmp_path, monkeypatch):
    monkeypatch.setattr(_client, "RETRY_BUDGET_S", 0.5)
    flaky = Flaky(create_app(KEY, tiny_factory(), sessions_dir=tmp_path), fail=10**6)
    with serve_engine(app=flaky) as url:
        service = _client.ServiceClient(base_url=url, api_key=KEY)
        with pytest.raises(_client.APIError) as e:
            service.create_lora_training_client(base_model=BASE)
        assert (e.value.status, e.value.code) == (503, "flaky")
        assert len(flaky.keys) > 2 and len(set(flaky.keys)) == 1
