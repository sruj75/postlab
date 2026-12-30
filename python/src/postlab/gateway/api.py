"""Tinker's HTTP API on localhost, for the official ``tinker`` SDK 0.43.0 (SPEC-gateway).

A call that can take a while gets a request id at once, and ``retrieve_future`` waits for its
answer. The SDK tries a 408, 409, 429 or 5xx again for minutes, so a refusal is always a 400.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import sys
import traceback
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from math import isfinite
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from postlab import _types as types
from postlab import models, progress
from postlab._client import APIError
from postlab.gateway import wire
from postlab.gateway.runs import MAX_NEW_TOKENS, Runs, Saved, in_short
from postlab.gateway.wire import AGAIN, MAX_TOKENS_PER_EXAMPLE, STOPPED, Refused, not_yet

NOT_SAMPLED_YET = (
    "topk_prompt_logprobs",
    "topk_sample_logprobs",
    "target_prompt_logprobs",
    "prompt_alt_tokens_k",
    "record_stability_info",
)
WAIT_S = 40.0  # the SDK gives up on one request after 45 s, and asks again
SAY_AGAIN_S = 10.0  # the same while a run has no Mac, so that the script hears why


class OnlyThisMac:
    """Needs the key on every call, and refuses web pages: they can reach localhost too."""

    def __init__(self, app, key: Callable[[], str]):
        self.app, self.key = app, key

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (refused := self._refuse(scope)):
            return await refused(scope, receive, send)
        return await self.app(scope, receive, send)

    def _refuse(self, scope) -> JSONResponse | None:
        headers = dict(scope["headers"])
        port = scope["server"][1]
        here = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}
        if headers.get(b"host") not in here or b"origin" in headers or b"sec-fetch-site" in headers:
            return _refusal("Only programs on this Mac may call PostLab.", 403)
        if not hmac.compare_digest(headers.get(b"x-api-key", b""), self.key().encode()):
            return _refusal("Wrong key. Start the script with: postlab start", 401)
        return None


def _refusal(message: str, status: int = 400) -> JSONResponse:
    headers = {"x-should-retry": "false"}
    return JSONResponse({"error": message}, status_code=status, headers=headers)


def in_words(e: Exception) -> str:
    if isinstance(e, Refused | APIError):
        return in_short(e)
    traceback.print_exception(e)  # to the log: a mistake of ours
    return f"Something went wrong inside PostLab ({type(e).__name__}). Its log says more."


async def _pid(port: int) -> int | None:
    """The script's process, so that we notice at once when it's over: the SDK doesn't say so."""
    if sys.platform != "darwin":
        return None
    args = ("-nP", f"-iTCP:{port}", "-sTCP:ESTABLISHED", "-Fpn")
    lsof = await asyncio.create_subprocess_exec(
        "/usr/sbin/lsof", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    out, _ = await lsof.communicate()
    pid = None
    for line in out.decode().splitlines():
        if line[0] == "p":
            pid = int(line[1:])
        elif line[0] == "n" and f":{port}->" in line:  # the script's end, not ours
            return pid
    return None


def checkpoint(saved: Saved | None) -> dict[str, Any] | None:
    if saved is None:
        return None
    return {
        "checkpoint_id": f"{saved.kind}/{saved.name}",
        "checkpoint_type": "training" if saved.kind == "weights" else "sampler",
        "time": saved.time,
        "tinker_path": saved.path,
        "user_metadata": saved.metadata,
        "base_model": saved.run.base_model,
    }


def create_app(
    key: Callable[[], str], runs: Runs, room_gb: Callable[[], Awaitable[float]]
) -> FastAPI:
    """``key`` is asked on every call: **New key…** replaces it. ``room_gb`` is the biggest model
    that a Mac online now takes."""

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        watch = asyncio.create_task(runs.watch())
        yield
        watch.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(OnlyThisMac, key=key)

    @app.exception_handler(Refused)
    async def _refused(_: Request, e: Refused):
        return _refusal(str(e))

    @app.exception_handler(ValidationError)
    async def _invalid(_: Request, e: ValidationError):
        first = e.errors()[0]
        name = ".".join(map(str, first["loc"]))
        if first["type"] == "extra_forbidden":
            return _refusal(str(not_yet(name)))
        return _refusal(f"{name}: {first['msg']}")

    @app.exception_handler(Exception)
    async def _ours(_: Request, e: Exception):
        return _refusal(in_words(e))

    api = APIRouter(prefix="/api/v1")

    @api.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @api.post("/client/config")
    async def config():
        # With parallel chunks the SDK sends a big batch's parts in any order.
        return {
            "pjwt_auth_enabled": False,
            "credential_default_source": "api_key",
            "parallel_fwdbwd_chunks": False,
        }

    @api.post("/client/dynamic_config")
    async def dynamic_config():
        return {}  # the SDK's own defaults

    @api.get("/get_server_capabilities")
    async def capabilities():
        fits = models.that_fit(await room_gb())
        about = {"trainable": True, "sampleable": True}
        about["max_context_length"] = MAX_TOKENS_PER_EXAMPLE
        return {"supported_models": [{"model_name": m.name, **about} for m in fits]}

    @api.post("/telemetry")
    async def telemetry():
        return {"status": "accepted"}  # the SDK's reports for Tinker: thrown away

    @api.post("/create_session")
    async def create_session(request: Request):
        b = await request.json()
        pid = await _pid(request.client.port)
        script = runs.script(b.get("display_name"), b.get("user_metadata"), pid)
        return {"type": "create_session", "session_id": script.id}

    @api.post("/session_heartbeat")
    async def heartbeat(request: Request):
        try:
            runs.script_of((await request.json())["session_id"])
        except Refused as e:
            return _refusal(str(e), 410)  # the SDK stops sending it
        return {"type": "session_heartbeat"}

    @api.post("/sessions/{script_id}/finish")
    async def finish(script_id: str, request: Request):
        """The script closed its ``ServiceClient``. Its calls so far still count."""
        script = runs.script_of(script_id)
        b = await request.json()
        if b.get("detail") == AGAIN:
            return {"status": "ok"}  # nothing is over: ``Runs.start`` puts the next in its place
        said = (b.get("reason") or {}).get("type"), b.get("detail")
        for run in list(runs.going.values()):
            if run.script is script or run.script.is_same_run(script):
                if run.last is not None:
                    await asyncio.wait([run.last])
                runs.finish_soon(run, script.end("The script ended.", *said))
        return {"status": "ok"}

    @api.post("/create_model")
    async def create_model(request: Request):
        b = await request.json()
        if (b.get("optimizer_config") or {}).get("type", "adamw") != "adamw":
            raise not_yet("the Dimuon optimizer")
        given = b.get("lora_config") or {}
        known = ("rank", "seed", "train_mlp", "train_attn", "train_unembed")
        lora = {k: given[k] for k in known if given.get(k) is not None}
        run = runs.create(
            b["session_id"], b["model_seq_id"], b["base_model"], lora, b.get("user_metadata")
        )

        async def work():
            await runs.start(run)
            return {"type": "create_model", "model_id": run.id}

        return {"request_id": runs.later(run, "create", work)}

    @api.post("/load_weights")
    async def load_weights(request: Request):
        """A new run that starts from a saved state."""
        b = await request.json()
        if (b.get("optimizer_config") or {}).get("type", "adamw") != "adamw":
            raise not_yet("the Dimuon optimizer")
        saved = runs.state(b["path"])
        if saved.kind != "weights":
            raise Refused(f"{saved.path} is only for sampling. Training needs a save_state.")
        old = saved.run
        if (b.get("base_model") or old.base_model) != old.base_model:
            raise Refused(f"{saved.path} is a state of {old.base_model}, and no other model.")
        run = runs.create(
            b["session_id"], b["model_seq_id"], old.base_model, old.lora, b.get("user_metadata")
        )

        async def work():
            await runs.start(run, saved, bool(b.get("optimizer")))
            return {"type": "load_weights", "path": saved.path, "model_id": run.id}

        return {"request_id": runs.later(run, "create", work)}

    @api.post("/save_weights")
    async def save_weights(request: Request):
        return save(await request.json(), "weights")

    @api.post("/save_weights_for_sampler")
    async def save_weights_for_sampler(request: Request):
        b = await request.json()
        if b.get("path") is not None:
            return save(b, "sampler_weights")
        if b.get("kind", "snapshot") != "snapshot":
            raise not_yet("sampling while the weights change")
        run = runs.run(b["model_id"])
        sampler = runs.sampler(
            run.script.id, b["sampling_session_seq_id"], base_model=run.base_model
        )

        async def work():
            await run.save_live(sampler)
            return {
                "type": "save_weights_for_sampler",
                "path": None,
                "sampling_session_id": sampler.id,
            }

        return {"request_id": runs.later(run, b["seq_id"], work)}

    def save(b: dict[str, Any], kind: Literal["weights", "sampler_weights"]):
        run, number = runs.run(b["model_id"]), b["seq_id"]
        name = b.get("path") or f"state-{number}"
        overwrite = bool(b.get("overwrite", kind == "sampler_weights"))
        args = (kind, name, overwrite, b.get("user_metadata"))
        return {"request_id": runs.save(run, number, *args)}

    @api.post("/create_sampling_session")
    async def create_sampling_session(request: Request):
        b = await request.json()
        if b.get("model_path"):
            saved = runs.state(b["model_path"])
            what = {
                "base_model": saved.run.base_model,
                "saved": saved,
                "path": saved.path,
            }
        else:
            what = {"base_model": b["base_model"]}
        sampler = runs.sampler(b["session_id"], b["sampling_session_seq_id"], **what)
        return {"type": "create_sampling_session", "sampling_session_id": sampler.id}

    @api.get("/samplers/{sampler_id}")
    async def get_sampler(sampler_id: str):
        s = known_sampler(sampler_id)
        return {"sampler_id": s.id, "base_model": s.base_model, "model_path": s.path}

    def known_sampler(sampler_id: str):
        if sampler_id not in runs.samplers:
            raise Refused("PostLab was restarted. Make a new sampling client.")
        return runs.samplers[sampler_id]

    @api.post("/asample")
    async def asample(request: Request):
        b = await request.json()
        for name in NOT_SAMPLED_YET:
            if b.get(name):
                raise not_yet(name)
        if not b.get("sampling_session_id"):
            raise not_yet("sampling without a sampling client")
        sampler = known_sampler(b["sampling_session_id"])
        prompt = wire.read_prompt(b["prompt"])
        params = types.SamplingParams.model_validate(b["sampling_params"])
        if (params.max_tokens or 0) > MAX_NEW_TOKENS:
            raise Refused(f"PostLab writes up to {MAX_NEW_TOKENS:,} tokens per answer for now.")
        count, last_n = b.get("num_samples", 1), b.get("prompt_logprobs_last_n")

        async def work():
            out = await runs.sample(sampler, prompt, count, params, bool(b.get("prompt_logprobs")))
            return wire.write_sample(out, last_n)

        request_id = runs.later(sampler, b["seq_id"], work)
        ids = [f"{request_id}:{i}" for i in range(count)]
        return {"request_id": request_id, "sample_sequence_ids": ids}

    @api.get("/training_runs/{run_id}")
    async def training_run(run_id: str):
        run = runs.run(run_id)
        states = {s.kind: s for s in runs.saved.values() if s.run is run and s.there}
        return {
            "training_run_id": run.id,
            "base_model": run.base_model,
            "model_owner": "you",
            "is_lora": True,
            "lora_rank": run.lora.get("rank"),
            "last_request_time": datetime.now(UTC),
            "last_checkpoint": checkpoint(states.get("weights")),
            "last_sampler_checkpoint": checkpoint(states.get("sampler_weights")),
            "user_metadata": run.metadata,
        }

    @api.get("/training_runs/{run_id}/checkpoints")
    async def checkpoints(run_id: str):
        run = runs.run(run_id)
        return {
            "checkpoints": [checkpoint(s) for s in runs.saved.values() if s.run is run and s.there]
        }

    @api.post("/weights_info")
    async def weights_info(request: Request):
        run = runs.state((await request.json())["tinker_path"]).run
        lora = {f"train_{k}": run.lora.get(f"train_{k}", True) for k in ("unembed", "mlp", "attn")}
        return {
            "base_model": run.base_model,
            "is_lora": True,
            "lora_rank": run.lora.get("rank"),
            **lora,
        }

    @api.get("/sessions/{script_id}")
    async def session(script_id: str):
        script = runs.script_of(script_id)
        return {
            "training_run_ids": [r.id for r in runs.runs.values() if r.script is script],
            "sampler_ids": [s.id for s in runs.samplers.values() if s.script is script],
            "user_metadata": script.metadata,
            "display_name": script.name,
        }

    @api.post("/get_info")
    async def get_info(request: Request):
        run = runs.run((await request.json())["model_id"])
        return {
            "type": "get_info",
            "model_id": run.id,
            "model_data": {"model_name": run.base_model, "tokenizer_id": run.base_model},
            "is_lora": True,
            "lora_rank": run.lora.get("rank"),
        }

    @api.post("/forward_backward")
    async def forward_backward(request: Request):
        r = await asyncio.to_thread(wire.read_forward_backward, await request.body())
        run = runs.run(r.model_id)

        async def work():
            out = await run.forward_backward(r.data, r.forward_only)
            return wire.write_forward_backward(out)

        return {"request_id": runs.later(run, r.seq_id, work)}

    @api.post("/optim_step")
    async def optim_step(request: Request):
        b = await request.json()
        run = runs.run(b["model_id"])
        if "adam_params" not in b:
            raise not_yet("the Dimuon optimizer")
        params = types.AdamParams.model_validate(b["adam_params"])

        async def work():
            return {"type": "optim_step", "metrics": (await run.optim_step(params)).metrics}

        return {"request_id": runs.later(run, b["seq_id"], work)}

    @api.post("/postlab/coming")
    async def coming(request: Request):
        """Not in the SDK: a recipe's run is getting ready, or (``over``) ended before it began."""
        b = await request.json()
        if (over := b.get("over")) is None:
            runs.announce(b["training_run_id"], b["name"], b["base_model"], b.get("pid"))
        elif over == "interrupted":
            runs.not_coming(b["training_run_id"], progress.Cancelled(step=0, why=STOPPED))
        else:
            error = progress.Error(
                code="recipe_failed", message=b.get("why") or "Its log says why."
            )
            runs.not_coming(b["training_run_id"], error)
        return {"status": "ok"}

    @api.post("/postlab/report")
    async def report(request: Request):
        """Not in the SDK: what a recipe worked out itself, such as a loss of its own."""
        b = await request.json()
        run = runs.run(b["model_id"])
        if run.numbers is not None:
            if b.get("loss") is not None or b.get("held_out") is not None:
                run.numbers.told(b.get("loss"), b.get("held_out"))
            if numbers := {k: float(v) for k, v in b.get("numbers", {}).items() if isfinite(v)}:
                run.journal.add(progress.Numbers(step=run.numbers.step, numbers=numbers))
        return {"status": "ok"}

    @api.post("/retrieve_future")
    async def retrieve_future(request: Request):
        request_id = (await request.json())["request_id"]
        answer = runs.answer(request_id)
        waits = runs.waits_for(request_id) is not None
        done, _ = await asyncio.wait([answer], timeout=SAY_AGAIN_S if waits else WAIT_S)
        if not done:
            again = {"type": "try_again", "request_id": request_id, "queue_state": "active"}
            if (why := runs.waits_for(request_id)) is not None:  # the SDK shows it
                again |= {"queue_state": "paused_capacity", "queue_state_reason": why.rstrip(".")}
            return again
        try:
            result = answer.result()
        except asyncio.CancelledError:
            return {"error": runs.why_cancelled(request_id), "category": "user"}
        except Exception as e:
            # "user": with any other category the SDK would sample again forever.
            return {"error": in_words(e), "category": "user"}
        if isinstance(result, bytes):
            return Response(result, media_type="application/x-protobuf")
        return result

    app.include_router(api)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def anything_else(path: str):
        raise not_yet(f"the call {path.removeprefix('api/v1/')!r}")

    return app
