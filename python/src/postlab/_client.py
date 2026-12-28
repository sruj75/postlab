"""Tinker-shaped clients over the engine's HTTP API (SPEC-sdk). Never imports PyTorch."""

from __future__ import annotations

import itertools
import os
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from postlab import _types as types
from postlab._futures import APIFuture
from postlab.net.code import PairingCode, is_pairing_code

M = TypeVar("M", bound=BaseModel)
OnProgress = Callable[[int, int], None]  # on_progress(done_bytes, total_bytes)

# Model loads can take minutes on first use (download), so reads get a long timeout.
_TIMEOUT = httpx.Timeout(connect=10.0, read=900.0, write=60.0, pool=10.0)
RETRY_BUDGET_S = 60.0  # total time a call keeps retrying (SPEC-sdk: Retries)
RETRY_BACKOFF_S = (0.5, 1.0, 2.0, 4.0, 8.0)  # then the last value again
# 5xx codes the host sends on purpose: retrying only delays the renter's error.
_FINAL_5XX = frozenset({"on_battery", "low_battery", "gpu_failed"})


class APIError(Exception):
    """An error response from the engine. ``code`` is stable (see SPEC-engine: Errors)."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class _Retry:
    """Waits between tries, and gives up ``RETRY_BUDGET_S`` after the first failure. The try before
    it doesn't count: a step can be slow, and a dead connection takes 30 s to break."""

    def __init__(self):
        self._deadline: float | None = None
        self._delays = itertools.chain(RETRY_BACKOFF_S, itertools.repeat(RETRY_BACKOFF_S[-1]))

    def wait(self, error: APIError) -> None:
        if self._deadline is None:
            self._deadline = time.monotonic() + RETRY_BUDGET_S
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise error
        time.sleep(min(next(self._delays), remaining))


def _unreachable(e: httpx.TransportError) -> APIError:
    return APIError(503, "unavailable", f"host unreachable ({type(e).__name__})")


class _Http:
    def __init__(self, base_url: str, api_key: str):
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=_TIMEOUT,
        )

    def post(self, path: str, body: BaseModel | None, response_model: type[M]) -> M:
        payload = body.model_dump(mode="json") if body is not None else None
        return response_model.model_validate(self._send("POST", path, json=payload).json())

    def delete(self, path: str, response_model: type[M]) -> M:
        return response_model.model_validate(self._send("DELETE", path).json())

    def get(self, path: str, response_model: type[M], params: dict | None = None) -> M:
        return response_model.model_validate(self._send("GET", path, params=params).json())

    def get_bytes(
        self, path: str, params: dict | None = None, on_progress: OnProgress | None = None
    ) -> bytes:
        """Download, continuing after a dropped connection from the last byte received."""
        got, etag = bytearray(), ""
        retry = _Retry()
        while True:
            headers = {"Range": f"bytes={len(got)}-", "If-Range": etag} if got and etag else {}
            try:
                with self._client.stream("GET", path, params=params, headers=headers) as r:
                    if r.status_code >= 400:
                        r.read()
                        retry.wait(self._retryable(r))
                        continue
                    if not r.headers.get("content-range", "").startswith(f"bytes {len(got)}-"):
                        got.clear()  # the whole file, from the start
                    etag = r.headers.get("etag", "")
                    total = len(got) + int(r.headers.get("content-length", 0))
                    for chunk in r.iter_raw():
                        got += chunk
                        retry = _Retry()  # it's moving, so the budget starts again
                        if on_progress:
                            on_progress(len(got), total)
                return bytes(got)
            except httpx.TransportError as e:
                retry.wait(_unreachable(e))

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Send once, retrying network errors and 5xx (not 507, not 503 on_battery or
        low_battery) with one Idempotency-Key."""
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        retry = _Retry()
        while True:
            try:
                r = self._client.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError as e:
                retry.wait(_unreachable(e))
            else:
                if r.status_code < 400:
                    return r
                retry.wait(self._retryable(r))

    def _retryable(self, r: httpx.Response) -> APIError:
        """The response's error if trying again could help; otherwise raises it."""
        error = self._error(r)
        if r.status_code < 500 or r.status_code == 507 or error.code in _FINAL_5XX:
            raise error
        return error

    @staticmethod
    def _error(r: httpx.Response) -> APIError:
        try:
            err = types.ErrorResponse.model_validate(r.json()).error
        except ValueError:
            return APIError(r.status_code, "http_error", r.text[:500])
        return APIError(r.status_code, err.code, err.message)


class ServiceClient:
    """Entry point, like ``tinker.ServiceClient``. Reads POSTLAB_BASE_URL / POSTLAB_API_KEY.

    ``base_url`` is a pairing code (``postlab://pair?…``), which carries the key and reaches the
    host over iroh, or an ``http://`` address, which needs ``api_key``."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None):
        base_url = base_url or os.environ.get("POSTLAB_BASE_URL")
        if base_url and is_pairing_code(base_url):
            from postlab.net import dial  # imports iroh

            code = PairingCode.parse(base_url)
            base_url, api_key = dial.local_url(code.endpoint_id), api_key or code.key
        api_key = api_key or os.environ.get("POSTLAB_API_KEY")
        if not base_url:
            raise ValueError("No host: pass base_url= or set POSTLAB_BASE_URL")
        if not api_key:
            raise ValueError("No key: pass api_key= or set POSTLAB_API_KEY")
        self.base_url = base_url
        self._http = _Http(base_url, api_key)

    def __repr__(self) -> str:
        return f"ServiceClient(base_url={self.base_url!r})"

    def create_lora_training_client(
        self,
        base_model: str,
        rank: int = 32,
        seed: int | None = None,
        train_mlp: bool = True,
        train_attn: bool = True,
        train_unembed: bool = True,
    ) -> TrainingClient:
        req = types.CreateSessionRequest(
            base_model=base_model,
            rank=rank,
            seed=seed,
            train_mlp=train_mlp,
            train_attn=train_attn,
            train_unembed=train_unembed,
        )
        resp = self._http.post("/v1/sessions", req, types.CreateSessionResponse)
        return TrainingClient(self._http, resp.session_id, base_model, resp.model_info)

    def create_training_client_from_state(self, path: str) -> TrainingClient:
        """Resume from a ``save_state`` path with the saved weights and a fresh optimizer."""
        return self._from_state(path, with_optimizer=False)

    def create_training_client_from_state_with_optimizer(self, path: str) -> TrainingClient:
        """Resume from a ``save_state`` path with the saved weights and Adam state."""
        return self._from_state(path, with_optimizer=True)

    def create_sampling_client(
        self, model_path: str | None = None, base_model: str | None = None
    ) -> SamplingClient:
        """Sample with a saved adapter (``model_path``) or the plain base model."""
        return SamplingClient(self._http, model_path=model_path, base_model=base_model)

    def get_server_capabilities(self) -> types.InfoResponse:
        """The host's chip, memory, power and limits (``GET /v1/info``)."""
        return self._http.get("/v1/info", types.InfoResponse)

    def _from_state(self, path: str, with_optimizer: bool) -> TrainingClient:
        req = types.FromStateRequest(path=path, with_optimizer=with_optimizer)
        resp = self._http.post("/v1/sessions/from_state", req, types.CreateSessionResponse)
        base_model = resp.model_info["base_model"]
        return TrainingClient(self._http, resp.session_id, base_model, resp.model_info)


class TrainingClient:
    """One remote LoRA session. Calls run in submission order on a background thread."""

    def __init__(self, http: _Http, session_id: str, base_model: str, model_info: dict[str, Any]):
        self._http = http
        self.session_id = session_id
        self.base_model = base_model
        self.model_info = model_info
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="postlab-client")
        self._tokenizer = None
        self._sampler_names = (f"sampler-{n:04d}" for n in itertools.count(1))

    def _submit(self, route: str, body: BaseModel, response_model: type[M]) -> APIFuture[M]:
        path = f"/v1/sessions/{self.session_id}/{route}"
        return APIFuture(self._worker.submit(self._http.post, path, body, response_model))

    def forward_backward(
        self,
        data: list[types.Datum],
        loss_fn: types.LossFnType,
        loss_fn_config: dict[str, float | str] | None = None,
    ) -> APIFuture[types.ForwardBackwardOutput]:
        req = types.ForwardBackwardRequest(
            data=data, loss_fn=loss_fn, loss_fn_config=loss_fn_config
        )
        return self._submit("forward_backward", req, types.ForwardBackwardOutput)

    def forward(
        self,
        data: list[types.Datum],
        loss_fn: types.LossFnType,
        loss_fn_config: dict[str, float | str] | None = None,
    ) -> APIFuture[types.ForwardBackwardOutput]:
        """Loss and logprobs without gradients."""
        req = types.ForwardBackwardRequest(
            data=data, loss_fn=loss_fn, loss_fn_config=loss_fn_config
        )
        return self._submit("forward", req, types.ForwardBackwardOutput)

    def optim_step(
        self,
        optim_params: types.AdamParams | None = None,
        *,
        adam_params: types.AdamParams | None = None,
    ) -> APIFuture[types.OptimStepResponse]:
        params = optim_params or adam_params or types.AdamParams()
        return self._submit(
            "optim_step", types.OptimStepRequest(adam_params=params), types.OptimStepResponse
        )

    def get_info(self) -> types.GetInfoResponse:
        """What this client was created with; like Tinker, never waits on the host."""
        return types.GetInfoResponse(
            type="get_info",
            model_data=types.ModelData(model_name=self.base_model, tokenizer_id=self.base_model),
            model_id=self.session_id,
            is_lora=True,
            lora_rank=self.model_info.get("rank"),
            model_name=self.base_model,
        )

    def save_state(self, name: str) -> APIFuture[types.SaveWeightsResponse]:
        """Save the adapter and optimizer state; resume later with ``from_state``."""
        req = types.SaveRequest(name=name)
        return self._submit("save_state", req, types.SaveWeightsResponse)

    def save_weights_for_sampler(self, name: str) -> APIFuture[types.SaveWeightsResponse]:
        """Save the adapter only, for sampling and download."""
        req = types.SaveRequest(name=name)
        return self._submit("save_weights_for_sampler", req, types.SaveWeightsResponse)

    def save_weights_and_get_sampling_client(self, name: str | None = None) -> SamplingClient:
        """Save the adapter after every queued call, then sample with it."""
        saved = self.save_weights_for_sampler(name or next(self._sampler_names)).result()
        return self.create_sampling_client(saved.path)

    def create_sampling_client(self, model_path: str) -> SamplingClient:
        return SamplingClient(self._http, model_path=model_path, tokenizer_model=self.base_model)

    def close(self) -> None:
        """PostLab-only: end the host session after queued calls finish, and delete its files."""
        path = f"/v1/sessions/{self.session_id}"
        self._worker.submit(self._http.delete, path, types.DeleteSessionResponse).result()

    def get_tokenizer(self):
        """The base model's Hugging Face tokenizer, loaded on this Mac (like Tinker)."""
        if self._tokenizer is None:
            self._tokenizer = load_tokenizer(self.base_model)
        return self._tokenizer


class SamplingClient:
    """Text generation on the host, like ``tinker.SamplingClient``."""

    def __init__(
        self,
        http: _Http,
        model_path: str | None = None,
        base_model: str | None = None,
        tokenizer_model: str | None = None,
    ):
        if (model_path is None) == (base_model is None):
            raise ValueError("pass exactly one of model_path or base_model")
        self._http = http
        self.model_path = model_path
        self.base_model = base_model
        self._tokenizer_model = tokenizer_model or base_model
        self._tokenizer = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="postlab-sampler")

    def __repr__(self) -> str:
        return f"SamplingClient(model_path={self.model_path!r}, base_model={self.base_model!r})"

    def sample(
        self,
        prompt: types.ModelInput,
        num_samples: int,
        sampling_params: types.SamplingParams,
    ) -> APIFuture[types.SampleResponse]:
        req = types.SampleRequest(
            model_path=self.model_path,
            base_model=self.base_model,
            prompt=prompt,
            num_samples=num_samples,
            sampling_params=sampling_params,
        )
        future = self._worker.submit(self._http.post, "/v1/sample", req, types.SampleResponse)
        return APIFuture(future)

    def get_tokenizer(self):
        if self._tokenizer_model is None:
            raise ValueError("base model unknown: create this client from a TrainingClient")
        if self._tokenizer is None:
            self._tokenizer = load_tokenizer(self._tokenizer_model)
        return self._tokenizer


def load_tokenizer(base_model: str, revision: str | None = None):
    """Hugging Face tokenizer for ``base_model``. Imported lazily: transformers is slow to load."""
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(base_model, revision=revision)
