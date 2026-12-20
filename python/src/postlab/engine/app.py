"""HTTP API of the engine (SPEC-engine). One session at a time, one ordered worker thread."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import re
import secrets
import sys
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import mlx.core as mx
from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from postlab import __version__, types
from postlab.engine import sampling
from postlab.engine.checkpoints import Store
from postlab.engine.errors import APIError
from postlab.engine.session import ModelFactory, Session, load_mlx_model


def log(**fields: Any) -> None:
    """One JSON object per stdout line; the app reads these for host status."""
    print(json.dumps(fields, separators=(",", ":")), file=sys.stdout, flush=True)


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = types.ErrorResponse(error=types.ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


CLEANUP_EVERY_S = 3600
IDEMPOTENCY_CACHE_SIZE = 64  # responses kept per session (SPEC-engine: Ordering and idempotency)
_MAX_SCOPES = 16
_GLOBAL = "_"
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


class EngineState:
    """The one active session plus the checkpoint store. Only the worker thread touches it."""

    def __init__(self, factory: ModelFactory, store: Store):
        self.factory = factory
        self.store = store
        self.session: Session | None = None
        self.replays = ReplayCache()

    def get(self, session_id: str) -> Session:
        if self.session is None or self.session.session_id != session_id:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        self.store.touch(session_id)
        return self.session

    def _start(self, req: types.CreateSessionRequest) -> Session:
        if self.session is not None:
            raise APIError(409, "busy", "This host is already running a session.")
        self.cleanup()
        session_id = "s_" + secrets.token_hex(6)
        session = Session.create(session_id, req, self.factory)
        self.store.open_session(session_id)
        return session

    def _started(self, session: Session) -> types.CreateSessionResponse:
        self.session = session
        log(event="session_started", session=session.session_id, base_model=session.base_model)
        return types.CreateSessionResponse(
            session_id=session.session_id, model_info=session.model_info
        )

    def create(self, req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        return self._started(self._start(req))

    def from_state(self, req: types.FromStateRequest) -> types.CreateSessionResponse:
        if self.session is not None:
            raise APIError(409, "busy", "This host is already running a session.")
        ref, saved = self.store.read_request(req.path)
        self.store.touch(ref.session_id)  # so the sweep in _start can't delete it under us
        session = self._start(types.CreateSessionRequest.model_validate(saved))
        try:
            self.store.restore(session, ref, req.with_optimizer)
        except BaseException:
            self.store.delete(session.session_id)
            raise
        return self._started(session)

    def save(self, session_id: str, kind: str, name: str) -> types.SaveWeightsResponse:
        path = self.store.save(self.get(session_id), kind, name)
        log(event="checkpoint_saved", session=session_id, kind=kind)
        save_type = "save_weights" if kind == "weights" else "save_weights_for_sampler"
        return types.SaveWeightsResponse(path=path, type=save_type)

    def delete(self, session_id: str) -> types.DeleteSessionResponse:
        active = self.session is not None and self.session.session_id == session_id
        if active:
            self.session = None
            mx.clear_cache()
        if not self.store.delete(session_id) and not active:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        log(event="session_deleted", session=session_id)
        return types.DeleteSessionResponse(session_id=session_id)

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
            adapter = sampling.adapter_off(session.model)
        else:
            config, weights = self.store.read_adapter(req.model_path)
            if config.get("model") != session.base_model:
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
            )

    def cleanup(self) -> None:
        keep = {self.session.session_id} if self.session is not None else set()
        for sid in self.store.cleanup(keep=keep):
            log(event="session_expired", session=sid)


def create_app(
    api_key: str, factory: ModelFactory = load_mlx_model, *, sessions_dir: Path
) -> FastAPI:
    if not api_key:
        raise ValueError("api_key must not be empty")
    state = EngineState(factory, Store(sessions_dir))
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="postlab-worker")
    expected = f"Bearer {api_key}".encode()

    async def run(fn, *args):
        return await asyncio.get_running_loop().run_in_executor(worker, fn, *args)

    async def once(request: Request, scope: str, fn, *args):
        """Run a mutating call at most once per Idempotency-Key."""
        key = request.headers.get("idempotency-key")
        route = f"{request.method} {request.url.path}"
        return await run(state.replays.run, key, scope, route, lambda: fn(*args))

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        async def sweep():
            while True:
                await run(state.cleanup)
                await asyncio.sleep(CLEANUP_EVERY_S)

        task = asyncio.create_task(sweep())
        yield
        task.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def require_key(authorization: str | None = Header(default=None)) -> None:
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected):
            raise APIError(401, "unauthorized", "Missing or wrong API key.")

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
        start = time.perf_counter()
        response = await call_next(request)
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

    api = APIRouter(prefix="/v1", dependencies=[Depends(require_key)])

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
    async def delete_session(request: Request, session_id: str) -> types.DeleteSessionResponse:
        return await once(request, session_id, state.delete, session_id)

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
    async def archive(path: str) -> Response:
        filename, data = await run(state.store.archive, path)
        return Response(
            data,
            media_type="application/gzip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @api.post("/sample")
    async def sample(request: Request, req: types.SampleRequest) -> types.SampleResponse:
        return await once(request, _GLOBAL, state.sample, req)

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
            request, session_id, lambda: state.get(session_id).optim_step(req.adam_params)
        )

    app.include_router(api)
    app.state.engine = state
    return app
