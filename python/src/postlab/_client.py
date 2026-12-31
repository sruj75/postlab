"""Calls to one engine on some Mac, for what waits for its answer (SPEC-engine: Retries). Never
imports PyTorch."""

from __future__ import annotations

import itertools
import time
import uuid
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from postlab import _types as types

M = TypeVar("M", bound=BaseModel)
OnProgress = Callable[[int, int], None]  # on_progress(done_bytes, total_bytes)

# Model loads can take minutes on first use (download), so reads get a long timeout.
_TIMEOUT = httpx.Timeout(connect=10.0, read=900.0, write=60.0, pool=10.0)
RETRY_BUDGET_S = 60.0  # total time a call keeps retrying (SPEC-engine: Retries)
RETRY_BACKOFF_S = (0.5, 1.0, 2.0, 4.0, 8.0)  # then the last value again
# 5xx codes the host sends on purpose: retrying only delays the renter's error.
_FINAL_5XX = frozenset({"on_battery", "low_battery", "not_available", "gpu_failed"})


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


class Engine:
    """``url`` is its address, or a way to it on this Mac, and ``key`` what it asks for."""

    def __init__(self, url: str, key: str):
        self._client = httpx.Client(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {key}"},
            timeout=_TIMEOUT,
        )

    def post(self, path: str, body: BaseModel | None, response_model: type[M]) -> M:
        payload = body.model_dump(mode="json") if body is not None else None
        return response_model.model_validate(self._send("POST", path, json=payload).json())

    def delete(self, path: str, response_model: type[M]) -> M:
        return response_model.model_validate(self._send("DELETE", path).json())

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


def load_tokenizer(base_model: str, revision: str | None = None):
    """Hugging Face tokenizer for ``base_model``. Imported lazily: transformers is slow to load."""
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(base_model, revision=revision)
