"""HTTP API of the engine (SPEC-engine). One session at a time, one ordered worker thread."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
import traceback
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

import torch
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from postlab import __version__
from postlab import _types as types
from postlab.engine import device, sampling
from postlab.engine import guards as host
from postlab.engine.checkpoints import Store
from postlab.engine.errors import APIError
from postlab.engine.guards import Guards
from postlab.engine.session import ModelFactory, Session, load_model


def log(**fields: Any) -> None:
    """One JSON object per stdout line; the app reads these for host status."""
    print(json.dumps(fields, separators=(",", ":")), file=sys.stdout, flush=True)


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = types.ErrorResponse(error=types.ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


CLEANUP_EVERY_S = 3600
IDLE_CHECK_EVERY_S = 60
ARCHIVE_CHUNK = 256 * 1024
IDLE_UNLOAD_S = 30 * 60  # an idle session leaves memory; its checkpoints stay
MAX_BODY_BYTES = 32 * 2**20
IDEMPOTENCY_CACHE_SIZE = 64  # responses kept per session (SPEC-engine: Ordering and idempotency)
_MAX_SCOPES = 16
StopReason = Literal["stopped_by_host", "on_battery", "low_battery"]
_PAUSES = ("on_battery", "low_battery")  # these keep the session's files, to carry on from later
MAX_STOPPED_REMEMBERED = 64  # sessions the host stopped, so their renters get 410
_GLOBAL = "_"
_spent: ContextVar[list[float] | None] = ContextVar("spent", default=None)  # seconds computed
_IDEMPOTENCY_KEY = re.compile(r"[\x21-\x7e]{1,128}")


class ReplayCache:
    """Outcomes of mutating calls by ``Idempotency-Key``, the last N per session.

    Runs on the worker thread, so a retry that arrives while the first attempt is still
    running waits behind it and then gets its cached outcome.
    """

    def __init__(self) -> None:
        self._scopes: OrderedDict[str, OrderedDict[str, tuple[str, Any]]] = OrderedDict()

    def run(self, key: str | None, scope: str, route: str, fn: Callable[[], Any]) -> Any:
        if key is None:
            return fn()
        if not _IDEMPOTENCY_KEY.fullmatch(key):
            raise APIError(422, "invalid_request", "Idempotency-Key must be 1-128 visible ASCII")
        entries = self._scopes.setdefault(scope, OrderedDict())
        self._scopes.move_to_end(scope)
        if key in entries:
            saved_route, outcome = entries[key]
            if saved_route != route:
                raise APIError(
                    422, "invalid_request", "Idempotency-Key was already used for another call"
                )
            log(event="idempotent_replay", route=route)
            if isinstance(outcome, APIError):
                raise outcome
            return outcome
        try:
            result = fn()
        except APIError as e:
            self._put(entries, key, (route, e))
            raise
        self._put(entries, key, (route, result))
        return result

    def _put(self, entries: OrderedDict, key: str, value: tuple[str, Any]) -> None:
        entries[key] = value
        while len(entries) > IDEMPOTENCY_CACHE_SIZE:
            entries.popitem(last=False)
        while len(self._scopes) > _MAX_SCOPES:
            self._scopes.popitem(last=False)


class RequireKey:
    """Every path except ``/v1/health`` needs the bearer key, even unknown paths."""

    def __init__(self, app, api_key: str):
        self.app = app
        self.expected = f"Bearer {api_key}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/v1/health":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                response = _error(401, "unauthorized", "Missing or wrong API key.")
                return await response(scope, receive, send)
        return await self.app(scope, receive, send)


class LimitBody:
    """Reads the body up to MAX_BODY_BYTES (with or without Content-Length), else 413."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_BODY_BYTES
        too_large = _error(413, "too_large", f"Request body is over {limit} bytes.")
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and length.isdigit() and int(length) > limit:
            return await too_large(scope, receive, send)
        chunks, total, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            body = message.get("body", b"")
            total += len(body)
            if total > limit:
                return await too_large(scope, receive, send)
            chunks.append(body)
            more = message.get("more_body", False)
        replay = [{"type": "http.request", "body": b"".join(chunks), "more_body": False}]

        async def replayed():
            return replay.pop() if replay else await receive()

        return await self.app(scope, replayed, send)


class EngineState:
    """The one active session plus the checkpoint store. Only the worker thread changes it;
    ``stopping`` is set from the event loop, and ``info`` reads from another thread."""

    def __init__(self, factory: ModelFactory, store: Store, guards: Guards):
        self.factory = factory
        self.store = store
        self.guards = guards
        self.session: Session | None = None
        # A session being made: its model may have to download first, which takes minutes.
        self.loading = False
        self.replays = ReplayCache()
        # Sessions the app stopped, and why, newest last, so the renter is told rather than
        # auto-resuming. Those stopped for the battery can be resumed once jobs are taken
        # again. Kept in memory only: a restarted engine forgets (then it's a 404).
        self.stopped: OrderedDict[str, StopReason] = OrderedDict()
        # Stops the app asked for that the worker hasn't run yet. Marked as soon as the
        # request arrives, so calls already queued behind a long step fail instead of running.
        self.stopping: dict[str, StopReason] = {}

    def _check_not_stopped(self, session_id: str) -> None:
        reason = self.stopped.get(session_id) or self.stopping.get(session_id)
        if reason == "stopped_by_host":
            raise APIError(410, "stopped_by_host", "The host stopped this job.")
        if reason == "on_battery":
            raise APIError(
                503,
                "on_battery",
                "The host is on battery; the job is paused until it's plugged in.",
            )
        if reason == "low_battery":
            raise APIError(
                503,
                "low_battery",
                "The host's battery is low; the job is paused until it's charged.",
            )

    def get(self, session_id: str) -> Session:
        self._check_not_stopped(session_id)
        if self.session is None or self.session.session_id != session_id:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        self.store.touch(session_id)
        self.session.last_used = time.monotonic()
        return self.session

    def optim_step(self, session_id: str, params: types.AdamParams) -> types.OptimStepResponse:
        session = self.get(session_id)
        out = session.optim_step(params)
        log(
            event="train_step",
            session=session_id,
            step=session.steps_done,
            tokens=session.tokens_seen,
            loss=None if session.last_loss is None else round(session.last_loss, 6),
            memory_gb=round(device.memory_bytes() / 2**30, 3),
        )
        return out

    def _start(self, req: types.CreateSessionRequest) -> Session:
        if self.session is not None:
            raise APIError(409, "busy", "This host is already running a session.")
        self.guards.check_power()
        host.check_model(req.base_model)
        self.guards.check_memory(req.base_model)
        self.cleanup()
        session_id = "s_" + secrets.token_hex(6)
        self.loading = True
        log(event="session_loading", base_model=req.base_model)
        try:
            session = Session.create(session_id, req, self.factory)
        except BaseException as e:
            self._not_started()
            if isinstance(e, APIError) or not isinstance(e, Exception):
                raise
            # download or load failed: tell the renter which model and why
            raise APIError(
                422, "invalid_request", f"Could not load {req.base_model}: {type(e).__name__}: {e}"
            ) from e
        self.store.open_session(session_id)
        return session

    def _not_started(self) -> None:
        self.loading = False
        log(event="session_load_failed")

    def _started(self, session: Session) -> types.CreateSessionResponse:
        session.room = self.guards.max_model_gb * 2**30
        session.model_info["tokens_at_once"] = session.tokens_at_once()
        self.session = session
        self.loading = False
        log(event="session_started", session=session.session_id, base_model=session.base_model)
        return types.CreateSessionResponse(
            session_id=session.session_id, model_info=session.model_info
        )

    def create(self, req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        return self._started(self._start(req))

    def from_state(self, req: types.FromStateRequest) -> types.CreateSessionResponse:
        """Resume from a checkpoint. The active session may rewind to one of its own."""
        self.guards.check_power()
        owner = self.store.resolve(req.path).session_id
        if self.stopped.get(owner) not in _PAUSES:
            self._check_not_stopped(owner)
        ref, saved = self.store.read_request(req.path)
        if req.with_optimizer and ref.kind != "weights":  # sampler weights were saved without it
            raise APIError(
                422, "invalid_request", "with_optimizer needs a save_state path (…/weights/…)"
            )
        if self.session is not None:
            if self.session.session_id != ref.session_id:
                raise APIError(409, "busy", "This host is already running a session.")
            log(event="session_unloaded", session=ref.session_id, reason="from_state")
            self.session = None  # its files stay: the checkpoint is about to be read
            device.free_unused()
        self.store.touch(ref.session_id)  # so the sweep in _start can't delete it under us
        session = self._start(types.CreateSessionRequest.model_validate(saved))
        try:
            self.store.restore(session, ref, req.with_optimizer)
        except BaseException:
            self._not_started()
            self.store.delete(session.session_id)
            raise
        return self._started(session)

    def save(self, session_id: str, kind: str, name: str) -> types.SaveWeightsResponse:
        path = self.store.save(self.get(session_id), kind, name)
        log(event="checkpoint_saved", session=session_id, kind=kind)
        if kind != "weights":  # it's trained, and may now wait for Finish: training held 2 GB more
            device.free_unused()
        save_type = "save_weights" if kind == "weights" else "save_weights_for_sampler"
        return types.SaveWeightsResponse(path=path, type=save_type)

    def delete(
        self, session_id: str, reason: StopReason | None = None
    ) -> types.DeleteSessionResponse:
        paused = self.stopped.get(session_id) in _PAUSES
        if session_id in self.stopped and not paused:  # not ``stopping``: that may be this call
            self._check_not_stopped(session_id)
        active = self.session is not None and self.session.session_id == session_id
        if active:
            self.session = None
            device.free_unused()
        if reason in _PAUSES and (active or paused):
            self._remember_stopped(session_id, reason)
            log(event="session_unloaded", session=session_id, reason=reason)
            return types.DeleteSessionResponse(session_id=session_id)
        self.stopped.pop(session_id, None)
        if not self.store.delete(session_id) and not active:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        if reason is not None:
            self._remember_stopped(session_id, reason)
            log(event="session_deleted", session=session_id, reason=reason)
        else:
            log(event="session_deleted", session=session_id)
        return types.DeleteSessionResponse(session_id=session_id)

    def end(self, session_id: str) -> types.DeleteSessionResponse:
        """The renter is done training: the memory is free for the next job, and the files stay
        for from_state and downloads, until they're deleted or 24 hours old."""
        self._check_not_stopped(session_id)
        if self.session is not None and self.session.session_id == session_id:
            self.session = None
            device.free_unused()
            log(event="session_unloaded", session=session_id, reason="ended")
        elif not self.store.session_dir(session_id).is_dir():
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        self.store.touch(session_id)
        return types.DeleteSessionResponse(session_id=session_id)

    def _remember_stopped(self, session_id: str, reason: StopReason) -> None:
        self.stopped[session_id] = reason
        while len(self.stopped) > MAX_STOPPED_REMEMBERED:
            self.stopped.popitem(last=False)

    def sample(self, req: types.SampleRequest) -> types.SampleResponse:
        if self.session is None:
            raise APIError(
                404, "session_not_found", "No model is loaded on this host. Start a session first."
            )
        session = self.get(self.session.session_id)
        if req.base_model is not None:
            if req.base_model != session.base_model:
                raise APIError(
                    422, "invalid_request", f"This host has {session.base_model} loaded."
                )
            adapter = session.model.disable_adapter()
        else:
            config, weights = self.store.read_adapter(req.model_path)
            if config.get("base_model_name_or_path") != session.base_model:
                raise APIError(
                    422, "invalid_request", "checkpoint does not match the loaded base model"
                )
            adapter = sampling.adapter_swapped(session, weights)
        with adapter:
            return sampling.generate(
                session.model,
                session.tokenizer,
                req.prompt.to_ints(),
                req.num_samples,
                req.sampling_params,
                req.prompt_logprobs,
            )

    def info(self) -> types.InfoResponse:
        return types.InfoResponse(
            **host.host_info(),
            engine=f"torch {torch.__version__}",
            busy=self.loading or self.session is not None,
            on_battery=self.guards.on_battery(),
            only_on_power=self.guards.only_on_power,
            battery_low=self.guards.battery_low(),
            max_model_gb=self.guards.max_model_gb,
        )

    def keep_alive(self, path: str) -> None:
        """The checkpoint's session is in use, if it's the loaded one."""
        session = self.session
        if session is not None and path.startswith(f"postlab://{session.session_id}/"):
            session.last_used = time.monotonic()

    def unload_idle(self, now: float | None = None) -> bool:
        """Drop a session unused for 30 minutes from memory; its files stay for from_state."""
        now = time.monotonic() if now is None else now
        if self.session is None or now - self.session.last_used <= IDLE_UNLOAD_S:
            return False
        log(event="session_unloaded", session=self.session.session_id, reason="idle")
        self.session = None
        device.free_unused()
        return True

    def cleanup(self) -> None:
        keep = {self.session.session_id} if self.session is not None else set()
        for sid in self.store.cleanup(keep=keep):
            log(event="session_expired", session=sid)


def _resume_from(request: Request, etag: str) -> int:
    """The first byte wanted, for ``Range: bytes=N-`` (the only form supported) when the file is
    still the one the client has the start of. Anything else gets the whole file, as HTTP allows."""
    wanted = re.fullmatch(r"bytes=(\d{1,15})-", request.headers.get("range", ""))
    if not wanted or request.headers.get("if-range", etag) != etag:
        return 0
    return int(wanted[1])


def create_app(
    api_key: str,
    factory: ModelFactory = load_model,
    *,
    sessions_dir: Path,
    guards: Guards | None = None,
) -> FastAPI:
    """The engine's app. ``guards`` defaults to no memory estimate and no battery rule;
    ``python -m postlab.engine`` passes the real ones."""
    if not api_key:
        raise ValueError("api_key must not be empty")
    state = EngineState(factory, Store(sessions_dir), guards or Guards())
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="postlab-worker")

    async def run(fn, *args):
        spent = _spent.get()  # None: not for a request

        def timed():
            began = time.perf_counter()
            try:
                return fn(*args)
            finally:
                if spent is not None:
                    spent.append(time.perf_counter() - began)

        try:
            return await asyncio.get_running_loop().run_in_executor(worker, timed)
        except (torch.AcceleratorError, torch.OutOfMemoryError) as e:
            traceback.print_exception(e)  # to the log: the renter gets it in plain words
            message = "The host's GPU gave up, most likely because its memory was full."
            raise APIError(500, "gpu_failed", message) from e

    async def once(request: Request, scope: str, fn, *args):
        """Run a mutating call at most once per Idempotency-Key."""
        key = request.headers.get("idempotency-key")
        route = f"{request.method} {request.url.path}"
        return await run(state.replays.run, key, scope, route, lambda: fn(*args))

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        async def sweep():
            last_cleanup = -float("inf")
            while True:
                await run(state.unload_idle)
                if time.monotonic() - last_cleanup >= CLEANUP_EVERY_S:
                    await run(state.cleanup)
                    last_cleanup = time.monotonic()
                await asyncio.sleep(IDLE_CHECK_EVERY_S)

        task = asyncio.create_task(sweep())
        yield
        task.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(LimitBody)  # inner: runs after the key check
    app.add_middleware(RequireKey, api_key=api_key)

    @app.exception_handler(APIError)
    async def _api_error(_: Request, exc: APIError):
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()))
        return _error(422, "invalid_request", f"{where}: {first.get('msg', 'invalid request')}")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        return _error(
            exc.status_code,
            "not_found" if exc.status_code == 404 else "http_error",
            str(exc.detail),
        )

    @app.middleware("http")
    async def _log_requests(request: Request, call_next):
        start, spent = time.perf_counter(), []
        _spent.set(spent)
        response = await call_next(request)
        if spent:  # so the renter can tell this Mac's work from the time on the way
            response.headers[types.COMPUTE_MS] = f"{sum(spent) * 1000:.1f}"
        log(
            event="request",
            method=request.method,
            route=request.url.path,
            status=response.status_code,
            ms=round((time.perf_counter() - start) * 1000, 1),
        )
        return response

    @app.get("/v1/health")
    async def health() -> types.HealthResponse:
        return types.HealthResponse(ok=True, version=__version__)

    api = APIRouter(prefix="/v1")

    @api.get("/info")
    async def info() -> types.InfoResponse:
        # Not on the worker: it only reads, and must answer while a long step runs.
        return await asyncio.to_thread(state.info)

    @api.post("/sessions")
    async def create_session(
        request: Request, req: types.CreateSessionRequest
    ) -> types.CreateSessionResponse:
        return await once(request, _GLOBAL, state.create, req)

    @api.post("/sessions/from_state")
    async def from_state(
        request: Request, req: types.FromStateRequest
    ) -> types.CreateSessionResponse:
        return await once(request, _GLOBAL, state.from_state, req)

    @api.delete("/sessions/{session_id}")
    async def delete_session(
        request: Request,
        session_id: str,
        reason: StopReason | None = None,
        keep_saved: bool = False,
    ) -> types.DeleteSessionResponse:
        """``keep_saved``: The renter ending a run, whose saved states can still be used.

        ``reason``: The app stopping a job (Stop job, unplugged, or battery at 30%). The
        renter's next call then gets 410 stopped_by_host, 503 on_battery or 503 low_battery.
        The battery ones only pause it: its files stay for from_state."""
        if keep_saved:
            if reason is not None:
                raise APIError(422, "invalid_request", "reason and keep_saved don't go together")
            return await once(request, session_id, state.end, session_id)
        if reason is None:
            return await once(request, session_id, state.delete, session_id)
        # Marked now, on the event loop, so calls already queued behind a long step fail
        # instead of running; cleared here too, even when ``once`` replays a cached answer.
        state.stopping[session_id] = reason
        try:
            return await once(request, session_id, state.delete, session_id, reason)
        finally:
            state.stopping.pop(session_id, None)

    @api.post("/sessions/{session_id}/save_state")
    async def save_state(
        request: Request, session_id: str, req: types.SaveRequest
    ) -> types.SaveWeightsResponse:
        return await once(request, session_id, state.save, session_id, "weights", req.name)

    @api.post("/sessions/{session_id}/save_weights_for_sampler")
    async def save_weights_for_sampler(
        request: Request, session_id: str, req: types.SaveRequest
    ) -> types.SaveWeightsResponse:
        return await once(request, session_id, state.save, session_id, "sampler_weights", req.name)

    @api.get("/weights/archive")
    async def archive(path: str, request: Request) -> Response:
        def build() -> tuple[str, bytes, str]:
            filename, data = state.store.archive(path)
            return filename, data, f'"{hashlib.sha256(data).hexdigest()}"'

        filename, data, etag = await run(build)
        start, total = _resume_from(request, etag), len(data)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "ETag": etag,
        }
        if start >= total:
            headers["Content-Range"] = f"bytes */{total}"
            return Response(status_code=416, headers=headers)
        headers["Content-Length"] = str(total - start)
        if start:
            headers["Content-Range"] = f"bytes {start}-{total - 1}/{total}"

        async def body():
            for at in range(start, total, ARCHIVE_CHUNK):
                state.keep_alive(path)  # a slow download mustn't look idle
                yield data[at : at + ARCHIVE_CHUNK]

        return StreamingResponse(
            body(),
            status_code=206 if start else 200,
            media_type="application/gzip",
            headers=headers,
        )

    @api.post("/sample")
    async def sample(request: Request, req: types.SampleRequest) -> types.SampleResponse:
        return await once(request, _GLOBAL, state.sample, req)

    @api.post("/sessions/{session_id}/forward")
    async def forward(
        session_id: str, req: types.ForwardBackwardRequest
    ) -> types.ForwardBackwardOutput:
        return await run(lambda: state.get(session_id).forward(req.data))

    @api.post("/sessions/{session_id}/forward_backward")
    async def forward_backward(
        request: Request, session_id: str, req: types.ForwardBackwardRequest
    ) -> types.ForwardBackwardOutput:
        return await once(
            request, session_id, lambda: state.get(session_id).forward_backward(req.data)
        )

    @api.post("/sessions/{session_id}/optim_step")
    async def optim_step(
        request: Request, session_id: str, req: types.OptimStepRequest
    ) -> types.OptimStepResponse:
        return await once(
            request, session_id, lambda: state.optim_step(session_id, req.adam_params)
        )

    app.include_router(api)
    app.state.engine = state
    return app
