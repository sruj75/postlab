"""HTTP API of the engine (SPEC-engine). One session at a time, one ordered worker thread."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from postlab import __version__, types
from postlab.engine.errors import APIError
from postlab.engine.session import ModelFactory, Session, load_mlx_model


def log(**fields: Any) -> None:
    """One JSON object per stdout line; the app reads these for host status."""
    print(json.dumps(fields, separators=(",", ":")), file=sys.stdout, flush=True)


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = types.ErrorResponse(error=types.ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


class EngineState:
    def __init__(self, factory: ModelFactory):
        self.factory = factory
        self.session: Session | None = None

    def get(self, session_id: str) -> Session:
        if self.session is None or self.session.session_id != session_id:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        return self.session

    def create(self, req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        if self.session is not None:
            raise APIError(409, "busy", "This host is already running a session.")
        session_id = "s_" + secrets.token_hex(6)
        self.session = Session.create(session_id, req, self.factory)
        log(event="session_started", session=session_id, base_model=req.base_model)
        return types.CreateSessionResponse(
            session_id=session_id, model_info=self.session.model_info
        )


def create_app(api_key: str, factory: ModelFactory = load_mlx_model) -> FastAPI:
    if not api_key:
        raise ValueError("api_key must not be empty")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    state = EngineState(factory)
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="postlab-worker")
    expected = f"Bearer {api_key}".encode()

    async def run(fn, *args):
        return await asyncio.get_running_loop().run_in_executor(worker, fn, *args)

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
    async def create_session(req: types.CreateSessionRequest) -> types.CreateSessionResponse:
        return await run(state.create, req)

    @api.post("/sessions/{session_id}/forward_backward")
    async def forward_backward(
        session_id: str, req: types.ForwardBackwardRequest
    ) -> types.ForwardBackwardOutput:
        return await run(lambda: state.get(session_id).forward_backward(req.data))

    @api.post("/sessions/{session_id}/optim_step")
    async def optim_step(session_id: str, req: types.OptimStepRequest) -> types.OptimStepResponse:
        return await run(lambda: state.get(session_id).optim_step(req.adam_params))

    app.include_router(api)
    app.state.engine = state
    return app
