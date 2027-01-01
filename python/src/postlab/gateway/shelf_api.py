"""Tinker's calls for what's saved: runs and their states. See ``shelf.py``."""

from __future__ import annotations

import hashlib
import hmac
import shutil
import time
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response

from postlab import models
from postlab._refused import Refused
from postlab.gateway.run import Run
from postlab.gateway.runs import Runs
from postlab.gateway.saved import Saved, now
from postlab.gateway.shelf import check_name

FILES = "/files/"
SIGNED_FOR_S = 3600
GB = 10**9
YOU = "you"
TYPES = {"weights": "training", "sampler_weights": "sampler", "external_weights": "external"}
# What the SDK's command line and the cookbook call the run that they make for a download. It gets
# no Mac: the files are here.
DOWNLOADS = ("tinker checkpoint download", "tinker_cookbook.weights.download")
NO_PUBLISHING = (
    "PostLab doesn't publish saved states: they're on your Mac. Download one to pass it on."
)
NOTHING_BILLED = "Nothing is billed on PostLab, so there's no usage to pay for."
NO_AUDIT_LOG = "PostLab has no organisations, so there's no audit log."


class Links:
    """Addresses that work without the key, for an hour: the SDK fetches files that way."""

    def __init__(self, secret: bytes):
        self._secret = secret

    def _sign(self, method: str, expires: str, what: str) -> str:
        text = f"{method} {expires} {what}".encode()
        return hmac.new(self._secret, text, hashlib.sha256).hexdigest()

    def make(self, request: Request, method: str, what: str) -> str:
        expires = str(int(time.time()) + SIGNED_FOR_S)
        start = f"http://{request.headers['host']}{FILES}"
        return f"{start}{expires}/{self._sign(method, expires, what)}/{quote(what)}"

    def check(self, method: str, expires: str, signature: str, what: str) -> None:
        good = hmac.compare_digest(self._sign(method, expires, what), signature)
        if not good or not expires.isdecimal() or int(expires) < time.time():
            raise Refused("This address doesn't work any more. Ask for a new one.")


def checkpoint(saved: Saved | None) -> dict[str, Any] | None:
    if saved is None:
        return None
    return {
        "checkpoint_id": f"{saved.kind}/{saved.name}",
        "checkpoint_type": TYPES[saved.kind],
        "time": saved.time,
        "tinker_path": saved.path,
        "size_bytes": saved.size,
        "user_metadata": saved.metadata,
        "expires_at": saved.expires,
        "base_model": saved.run.base_model,
    }


def about_run(run: Run) -> dict[str, Any]:
    newest = {s.kind: s for s in run.states if s.there}
    return {
        "training_run_id": run.id,
        "base_model": run.base_model,
        "model_owner": YOU,
        "is_lora": True,
        "lora_rank": run.lora.get("rank"),
        "last_request_time": run.asked,
        "last_checkpoint": checkpoint(newest.get("weights")),
        "last_sampler_checkpoint": checkpoint(newest.get("sampler_weights")),
        "user_metadata": run.metadata,
    }


def page(found: list[Any], limit: int, offset: int) -> tuple[list[Any], dict[str, int]]:
    if limit < 0 or offset < 0:
        raise Refused("limit and offset can't be negative.")
    about = {"offset": offset, "limit": limit, "total_count": len(found)}
    return found[offset : offset + limit], about


def _is_mine(b: dict[str, Any]) -> bool:
    owner = b.get("owner") or {}
    return owner.get("type") != "user" or YOU in owner.get("owner_urns", [])


def _has(metadata: dict[str, Any] | None, asked: dict[str, str] | None) -> bool:
    return all((metadata or {}).get(k) == v for k, v in (asked or {}).items())


def _from(found: Iterable[Saved], b: dict[str, Any]) -> tuple[list[Saved], dict | None]:
    """One page, newest first, and where the next one begins."""
    limit, cursor = b.get("limit", 50), b.get("cursor")
    ordered = sorted(found, key=_age, reverse=True)
    if cursor:
        last = datetime.fromisoformat(cursor["last_created_at"]), cursor["last_checkpoint_uuid"]
        ordered = [s for s in ordered if _age(s) < last]
    shown, more = ordered[:limit], len(ordered) > limit
    if not more or not shown:
        return shown, None
    time, path = _age(shown[-1])
    return shown, {"last_created_at": time, "last_checkpoint_uuid": path}


def _age(saved: Saved) -> tuple[datetime, str]:
    return saved.time, saved.path


def routes(runs: Runs, links: Links) -> tuple[APIRouter, APIRouter]:
    """Tinker's calls, and the files."""
    api, files, shelf = APIRouter(prefix="/api/v1"), APIRouter(prefix=FILES.rstrip("/")), runs.shelf

    def of_run(run_id: str) -> Run:
        if run_id not in runs.runs:
            raise Refused(f"PostLab doesn't know the run {run_id!r}.")
        return runs.runs[run_id]

    def all_states() -> list[Saved]:
        """Newest first."""
        there = [s for s in runs.saved.values() if s.there]
        return sorted(there, key=lambda s: s.time, reverse=True)

    # Runs

    @api.get("/training_runs")
    async def training_runs(limit: int = 20, offset: int = 0):
        found = [
            run
            for run in runs.runs.values()
            if run.home is not None and (run.states or not run.made_only_for_states)
        ]
        found.sort(key=lambda run: run.asked, reverse=True)
        shown, cursor = page(found, limit, offset)
        return {"training_runs": [about_run(run) for run in shown], "cursor": cursor}

    @api.get("/training_runs/{run_id}")
    async def training_run(run_id: str):
        return about_run(of_run(run_id))

    @api.get("/training_runs/{run_id}/checkpoints")
    async def of_one_run(run_id: str):
        run = of_run(run_id)
        return {"checkpoints": [checkpoint(s) for s in all_states() if s.run is run]}

    @api.post("/weights_info")
    async def weights_info(request: Request):
        run = runs.state((await request.json())["tinker_path"]).run
        lora = {f"train_{k}": run.lora.get(f"train_{k}", True) for k in ("unembed", "mlp", "attn")}
        if (shape := models.shape_of(run.base_model)) is not None and shape.tied:
            lora["train_unembed"] = False  # it has none of its own
        return {
            "base_model": run.base_model,
            "is_lora": True,
            "lora_rank": run.lora.get("rank"),
            **lora,
        }

    # States

    @api.get("/checkpoints")
    async def checkpoints(limit: int = 100, offset: int = 0):
        shown, cursor = page(all_states(), limit, offset)
        return {"checkpoints": [checkpoint(s) for s in shown], "cursor": cursor}

    @api.post("/checkpoints/search")
    async def search_checkpoints(request: Request):
        b = await request.json()
        found = [
            s
            for s in all_states()
            if _is_mine(b)
            and b.get("checkpoint_type") in (None, TYPES[s.kind])
            and (b.get("base_models") is None or s.run.base_model in b["base_models"])
            and _has(s.metadata, b.get("user_metadata"))
        ]
        shown, cursor = _from(found, b)
        return {"checkpoints": [checkpoint(s) for s in shown], "next_cursor": cursor}

    @api.delete("/training_runs/{run_id}/checkpoints/{kind}/{name}")
    async def delete(run_id: str, kind: str, name: str):
        shelf.delete(shelf.saved(run_id, f"{kind}/{name}"))
        return Response(status_code=204)

    @api.put("/training_runs/{run_id}/checkpoints/{kind}/{name}/ttl")
    async def expiry(run_id: str, kind: str, name: str, request: Request):
        seconds = (await request.json()).get("ttl_seconds")
        shelf.set_expiry(shelf.saved(run_id, f"{kind}/{name}"), seconds)
        return Response(status_code=204)

    @api.api_route(
        "/training_runs/{run_id}/checkpoints/{kind}/{name}/publish", methods=["POST", "DELETE"]
    )
    async def publish(run_id: str, kind: str, name: str):
        raise Refused(NO_PUBLISHING)

    # Files

    @api.post("/save_weights_external")
    async def save_weights_external(request: Request):
        b = await request.json()
        run = runs.run(b["model_id"])
        check_name(b["path"])

        async def work():
            download = run.origin[0] if run.made_only_for_states and run.origin else None
            source = download.here if download else await run.adapter_here()
            try:
                path = await shelf.export(run, source, b["path"], b)
            finally:
                if not download:
                    shutil.rmtree(source, ignore_errors=True)
            size = runs.saved[path].size
            return {"type": "save_weights_external", "path": path, "size_bytes": size}

        return {"request_id": runs.later(run, b["seq_id"], work)}

    @api.get("/training_runs/{run_id}/checkpoints/{kind}/{name}/external_weights_urls")
    async def urls(run_id: str, kind: str, name: str, request: Request):
        saved = shelf.saved(run_id, f"{kind}/{name}")
        made = {
            file: links.make(request, "GET", f"{run_id}/{kind}/{name}/{file}")
            for file in shelf.files_of(saved)
        }
        return {"urls": made, "expires": _in_an_hour()}

    @files.get("/{expires}/{signature}/{what:path}")
    async def file(expires: str, signature: str, what: str):
        links.check("GET", expires, signature, what)
        state, _, name = what.rpartition("/")
        content = shelf.file(runs.state(f"tinker://{state}"), name)
        if isinstance(content, Path):
            return FileResponse(content, media_type="application/octet-stream")
        return Response(content, media_type="application/json")

    # The room it takes, and what there isn't

    @api.get("/billing/usage/checkpoints/current")
    async def room_taken():
        sizes = [s.size or 0 for s in all_states()]
        about = {
            "project_id": "default",
            "checkpoint_count": len(sizes),
            "size_bytes": sum(sizes),
            "size_gigabytes": sum(sizes) / GB,
            "estimated_monthly_cost_usd": 0.0,
        }
        return {"data": [about] if sizes else []}

    @api.get("/billing/usage/events")
    async def billing():
        raise Refused(NOTHING_BILLED)

    @api.get("/audit")
    async def audit():
        raise Refused(NO_AUDIT_LOG)

    return api, files


def is_download(b: dict[str, Any], saved: Saved) -> bool:
    """The SDK loads a state into a new run only to download it. That needs no Mac if it's here."""
    made_by = (b.get("user_metadata") or {}).get("created_by")
    return made_by in DOWNLOADS and saved.here is not None


def _in_an_hour() -> str:
    return (now() + timedelta(seconds=SIGNED_FOR_S)).isoformat()
