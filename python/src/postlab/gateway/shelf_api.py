"""Tinker's calls for what's saved: scripts (it calls them sessions), runs and states. See
``shelf.py``."""

from __future__ import annotations

import asyncio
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
from postlab.gateway import trace
from postlab.gateway.runs import Run, Runs, Saved, Script
from postlab.gateway.shelf import DOWNLOADS, check_name, now
from postlab.gateway.wire import Refused

FILES = "/files/"
SIGNED_FOR_S = 3600
GB = 10**9
PROJECT = "default"
YOU = "you"
TYPES = {"weights": "training", "sampler_weights": "sampler", "external_weights": "external"}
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


def project_of(script: Script) -> str:
    return script.project or PROJECT


def page(found: list[Any], limit: int, offset: int) -> tuple[list[Any], dict[str, int]]:
    if limit < 0 or offset < 0:
        raise Refused("limit and offset can't be negative.")
    about = {"offset": offset, "limit": limit, "total_count": len(found)}
    return found[offset : offset + limit], about


def status(script: Script) -> dict[str, Any] | None:
    if script.said is not None:
        return {"type": "client_finished", "reason": {"type": script.said}}
    return {"type": "active"} if script.goes_on else None


def _is_asked_for(script: Script, queries: list[dict[str, Any]] | None) -> bool:
    if queries is None:
        return True
    is_ = status(script) or {"type": None}
    for q in queries:
        if q["type"] == is_["type"]:
            reasons = q.get("reasons")
            if reasons is None or is_["reason"]["type"] in reasons:
                return True
    return False


def _is_mine(b: dict[str, Any]) -> bool:
    owner = b.get("owner") or {}
    return owner.get("type") != "user" or YOU in owner.get("owner_urns", [])


def _has(metadata: dict[str, Any] | None, asked: dict[str, str] | None) -> bool:
    return all((metadata or {}).get(k) == v for k, v in (asked or {}).items())


def _from(found: Iterable[tuple[datetime, str, Any]], b: dict[str, Any], id_name: str) -> Any:
    """One page, newest first, and where the next one begins."""
    limit, cursor = b.get("limit", 50), b.get("cursor")
    ordered = sorted(found, key=lambda one: one[:2], reverse=True)
    if cursor:
        last = datetime.fromisoformat(cursor["last_created_at"]), cursor[id_name]
        ordered = [one for one in ordered if one[:2] < last]
    shown, more = ordered[:limit], len(ordered) > limit
    if not more or not shown:
        return [one[2] for one in shown], None
    return [one[2] for one in shown], {"last_created_at": shown[-1][0], id_name: shown[-1][1]}


def routes(runs: Runs, links: Links) -> tuple[APIRouter, APIRouter]:
    """Tinker's calls, and the files."""
    api, files, shelf = APIRouter(prefix="/api/v1"), APIRouter(prefix=FILES.rstrip("/")), runs.shelf

    def of_run(run_id: str) -> Run:
        if run_id not in runs.runs:
            raise Refused(f"PostLab doesn't know the run {run_id!r}.")
        return runs.runs[run_id]

    def of_script(script_id: str) -> Script:
        if script_id not in shelf.scripts:
            raise Refused(f"PostLab doesn't know the session {script_id!r}.")
        return shelf.scripts[script_id]

    def all_states() -> list[Saved]:
        """Newest first."""
        there = [s for s in runs.saved.values() if s.there]
        return sorted(there, key=lambda s: s.time, reverse=True)

    # Runs

    @api.get("/training_runs")
    async def training_runs(limit: int = 20, offset: int = 0, project_id: str | None = None):
        found = [
            run
            for run in runs.runs.values()
            if run.home is not None
            and (run.states or not run.made_only_for_states)
            and project_id in (None, project_of(run.script))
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
            (s.time, s.path, checkpoint(s))
            for s in all_states()
            if _is_mine(b)
            and b.get("checkpoint_type") in (None, TYPES[s.kind])
            and (b.get("base_models") is None or s.run.base_model in b["base_models"])
            and (b.get("project_ids") is None or project_of(s.run.script) in b["project_ids"])
            and _has(s.metadata, b.get("user_metadata"))
        ]
        shown, cursor = _from(found, b, "last_checkpoint_uuid")
        return {"checkpoints": shown, "next_cursor": cursor}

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

    @api.post("/copy_weights")
    async def copy_weights(request: Request):
        key = request.headers.get("x-idempotency-key")
        return {"tinker_path": await shelf.copy(await request.json(), key)}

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
            file: links.make(request, "GET", f"state/{run_id}/{kind}/{name}/{file}")
            for file in shelf.files_of(saved)
        }
        return {"urls": made, "expires": _in_an_hour()}

    @api.post("/external_weights_upload_start")
    async def upload_start(request: Request):
        upload = shelf.begin_upload(await request.json())
        names = ("adapter_config.json", "adapter_model.safetensors")
        made = {
            name: {"url": links.make(request, "PUT", f"upload/{upload}/{name}"), "headers": {}}
            for name in names
        }
        return {"upload_id": upload, "urls_v2": made, "expires": _in_an_hour()}

    @api.post("/external_weights_upload_finish")
    async def upload_finish(request: Request):
        upload = (await request.json())["upload_id"]
        return {"tinker_path": await shelf.end_upload(upload)}

    @files.get("/{expires}/{signature}/{what:path}")
    async def file(expires: str, signature: str, what: str):
        links.check("GET", expires, signature, what)
        kind, _, rest = what.partition("/")
        if kind == "trace":
            text = trace.of([r for r in runs.runs.values() if r.script.id == rest])
            return Response(text, media_type="application/json")
        state, _, name = rest.rpartition("/")
        content = shelf.file(runs.state(f"tinker://{state}"), name)
        if isinstance(content, Path):
            return FileResponse(content, media_type="application/octet-stream")
        return Response(content, media_type="application/json")

    @files.put("/{expires}/{signature}/{what:path}")
    async def put_file(expires: str, signature: str, what: str, request: Request):
        links.check("PUT", expires, signature, what)
        _, upload, name = what.split("/")
        with shelf.coming(upload, name).open("wb") as f:
            async for data in request.stream():
                await asyncio.to_thread(f.write, data)
        return Response(status_code=200)

    # Scripts

    @api.get("/sessions")
    async def sessions(limit: int = 20, offset: int = 0):
        found = sorted(shelf.scripts.values(), key=lambda s: s.created, reverse=True)
        return {"sessions": [s.id for s in page(found, limit, offset)[0]]}

    @api.post("/sessions/search")
    async def search_sessions(request: Request):
        b = await request.json()
        found = [
            (s.created, s.id, summary(s))
            for s in shelf.scripts.values()
            if _is_mine(b)
            and _is_named(s, b)
            and _is_asked_for(s, b.get("statuses"))
            and (b.get("project_ids") is None or project_of(s) in b["project_ids"])
            and _has(s.metadata, b.get("user_metadata"))
        ]
        shown, cursor = _from(found, b, "last_session_id")
        return {"sessions": shown, "next_cursor": cursor}

    def _is_named(s: Script, b: dict[str, Any]) -> bool:
        id_, name = b.get("session_id"), b.get("display_name")
        if id_ is None and name is None:
            return True
        words = (name or "").lower().split()
        by_name = bool(words) and all(word in (s.name or "").lower() for word in words)
        return s.id == id_ or by_name

    def summary(script: Script) -> dict[str, Any]:
        states = [s for s in runs.saved.values() if s.run.script is script and s.there]
        return {
            "session_id": script.id,
            "created_at": script.created,
            "owner": YOU,
            "project_id": project_of(script),
            "status": status(script),
            "checkpoints_count": len(states),
            "display_name": script.name,
            "user_metadata": script.metadata,
            "checkpoint_storage_bytes": sum(s.size or 0 for s in states),
        }

    @api.get("/sessions/{script_id}")
    async def session(script_id: str):
        script = of_script(script_id)
        return {
            "training_run_ids": [r.id for r in runs.runs.values() if r.script is script],
            "sampler_ids": [s.id for s in runs.samplers.values() if s.script is script],
            "user_metadata": script.metadata,
            "display_name": script.name,
        }

    @api.put("/sessions/{script_id}/project")
    async def project(script_id: str, request: Request):
        script = of_script(script_id)
        script.project = (await request.json())["project_id"]
        shelf.keep_script(script)
        return Response(status_code=204)

    @api.get("/sessions/{script_id}/trace_export")
    async def trace_export(script_id: str, request: Request):
        of_script(script_id)
        return {"status": "ready", "url": links.make(request, "GET", f"trace/{script_id}")}

    # The room it takes, and what there isn't

    @api.get("/billing/usage/checkpoints/current")
    async def room_taken(project_id: str | None = None):
        by_project: dict[str, list[int]] = {}
        for s in all_states():
            by_project.setdefault(project_of(s.run.script), []).append(s.size or 0)
        return {
            "data": [
                {
                    "project_id": name,
                    "checkpoint_count": len(sizes),
                    "size_bytes": sum(sizes),
                    "size_gigabytes": sum(sizes) / GB,
                    "estimated_monthly_cost_usd": 0.0,
                }
                for name, sizes in by_project.items()
                if project_id in (None, name)
            ]
        }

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
