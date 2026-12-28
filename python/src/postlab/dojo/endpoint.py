"""Ask a trained model, with Modal Dojo's interface (modal-dojo 0.1.3).

A process on this Mac takes the questions, in the format of OpenAI's chat completions, and another
Mac answers. For now that's the one that trained the model (SPEC-ready-runs).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import httpx

from postlab import models
from postlab.dojo import process
from postlab.dojo.errors import DojoConfigError, DojoError
from postlab.dojo.models import ModelConfig
from postlab.dojo.run import Checkpoint, postlab_is_there

ENDING_S = 30.0


def endpoints_dir() -> Path:
    return process.rent_dir() / "endpoints"


class Endpoint:
    """It's there until it's stopped, and has a Mac only while there are questions."""

    url: str
    endpoint_id: str
    model_name: str
    requires_proxy_auth: bool  # here: TINKER_API_KEY, as a bearer token

    def __init__(self, url: str, *, endpoint_id: str, model_name: str, requires_proxy_auth: bool):
        self.url = url.rstrip("/")
        self.endpoint_id = endpoint_id
        self.model_name = model_name
        self.requires_proxy_auth = requires_proxy_auth

    @classmethod
    def launch(
        cls,
        model: ModelConfig | str,
        checkpoint: Checkpoint | None = None,
        *,
        endpoint_name: str | None = None,
        unauthenticated: bool = False,
        routing_region: str | None = None,
        environment: str | None = None,
        colocate_compute: bool = False,
        wait_timeout_sec: float = 15 * 60,
        recreate_if_existing: bool = False,
    ) -> Endpoint:
        """Without a checkpoint it's the untrained model. Doesn't wait until a Mac has it."""
        elsewhere = {
            "routing_region": routing_region,
            "environment": environment,
            "colocate_compute": colocate_compute,
        }
        if given := [name for name, value in elsewhere.items() if value]:
            print(f"PostLab picks the Mac, so these do nothing: {', '.join(given)}")
        name = model if isinstance(model, str) else model.model_name
        path = checkpoint.path if checkpoint else getattr(model, "model_path", None)
        try:
            models.file_for(name)
        except ValueError as e:
            raise DojoConfigError(str(e)) from None
        if path and not path.startswith("tinker://"):
            raise DojoConfigError(f"{path!r} isn't a checkpoint of PostLab's.")
        about = {
            "model_name": name,
            "revision": getattr(model, "revision", None),
            "path": path,
            "requires_proxy_auth": not unauthenticated,
        }
        endpoint_id = endpoint_name or (
            "ep-" + hashlib.sha256(json.dumps(about, sort_keys=True).encode()).hexdigest()[:12]
        )
        if Path(endpoint_id).name != endpoint_id or endpoint_id.startswith("."):
            raise DojoConfigError(f"{endpoint_id!r} can't be a name.")
        folder = endpoints_dir() / endpoint_id
        if recreate_if_existing:
            _stop(folder)
        postlab_is_there()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        held = process.lock(folder)
        if held is not None:
            try:
                (folder / "url").unlink(missing_ok=True)
                process.write_json(folder / "settings.json", about)
                process.start("postlab.dojo.serve", folder, held)
            finally:
                os.close(held)
        elif json.loads((folder / "settings.json").read_text()) != about:
            raise DojoError(
                f"There's already another endpoint {endpoint_id!r}. "
                "recreate_if_existing=True replaces it."
            )
        until = time.monotonic() + wait_timeout_sec
        while not (folder / "url").exists():
            if not process.is_alive(folder):
                raise DojoError(f"The endpoint didn't start. {folder / 'run.log'} says why.")
            if time.monotonic() >= until:
                raise TimeoutError(f"Timed out waiting for a URL for endpoint {endpoint_id!r}")
            time.sleep(0.05)
        return cls(
            (folder / "url").read_text(),
            endpoint_id=endpoint_id,
            model_name=name,
            requires_proxy_auth=not unauthenticated,
        )

    def stop(self) -> None:
        _stop(endpoints_dir() / self.endpoint_id)

    def wait_until_ready(self, timeout: float = 15 * 60) -> None:
        """Until a Mac has the model. Raises if none can have it."""
        until = time.monotonic() + timeout
        while True:
            left = until - time.monotonic()
            if left <= 0:
                raise TimeoutError(
                    f"Timed out waiting for endpoint {self.endpoint_id} at {self.url} "
                    "to become ready"
                )
            try:
                r = httpx.get(f"{self.url}/v1/models", headers=self._headers(), timeout=left)
            except httpx.TimeoutException:
                continue
            return _check(r)

    def chat(
        self,
        messages: list[dict[str, Any]],
        timeout: int = 120,
        max_attempts: int = 4,
        **extra: Any,
    ) -> dict:
        """The answer's ``message``. ``extra`` is what else a chat completion can have."""
        body = {"model": self.model_name, "messages": messages, **extra}
        for attempt in range(1, max_attempts + 1):
            try:
                r = httpx.post(
                    f"{self.url}/v1/chat/completions",
                    json=body,
                    headers=self._headers(),
                    timeout=timeout,
                )
                _check(r)
                return r.json()["choices"][0]["message"]
            except httpx.RequestError:
                if attempt == max_attempts:
                    raise
                time.sleep(min(2 * attempt, 5))
        raise ValueError("max_attempts must be 1 or more")

    def _headers(self) -> dict[str, str]:
        if not self.requires_proxy_auth:
            return {}
        key = os.environ.get("TINKER_API_KEY")
        if not key:
            raise DojoConfigError("Set TINKER_API_KEY first. PostLab's start page has it to copy.")
        return {"Authorization": f"Bearer {key}"}


def _check(r: httpx.Response) -> None:
    if r.status_code != 200:
        raise RuntimeError(r.json()["error"]["message"])


def _stop(folder: Path) -> None:
    if not folder.exists():
        return
    process.stop(folder)
    until = time.monotonic() + ENDING_S
    while process.is_alive(folder):
        if time.monotonic() >= until:
            raise DojoError(f"The endpoint {folder.name} doesn't stop.")
        time.sleep(0.05)
    shutil.rmtree(folder)
