"""HTTP API of the engine (SPEC-engine). One session at a time, one ordered worker thread."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
import traceback
from collections import OrderedDict, deque
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

import torch
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from postlab import __version__
from postlab import _types as types
from postlab.engine import device, sampling, states
from postlab.engine import guards as host
from postlab.engine.checkpoints import HERE, Store
from postlab.engine.errors import APIError
from postlab.engine.guards import Guards
from postlab.engine.hold import Hold
from postlab.engine.mail import REACH, CalledOff, Post, Ways
from postlab.engine.session import ModelFactory, Session, load_model
from postlab.engine.together import Together
from postlab.engine.turns import Turns
from postlab.tunnel.people import People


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
KEPT_WORK = 256  # with other Macs: asked for again, it's the same
IDEMPOTENCY_CACHE_SIZE = 64  # responses kept per session (SPEC-engine: Ordering and idempotency)
_MAX_SCOPES = 16
StopReason = Literal["stopped_by_host", "on_battery", "low_battery", "not_available"]
Stopped = StopReason | Literal["gave_way"]
# These keep the session's files, to carry on from later.
_PAUSES = ("on_battery", "low_battery", "not_available")
MAX_STOPPED_REMEMBERED = 64  # sessions the host stopped, so their renters get 410
_GAVE_WAY = "It helped with a run, and made room for another one."
_GLOBAL = "_"
_spent: ContextVar[list[float] | None] = ContextVar("spent", default=None)  # seconds computed
_MAIL = re.compile(r"/v1/sessions/([\w-]+)/mail/[\w.-]+")
WORKS_ON_IT = "a Mac of the same run"  # nobody's ID: those are hexadecimal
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
    """Who's asking. A connection of the user's, as ``people`` knows from the network side, or a
    program on this Mac, which needs the bearer key on every path except ``/v1/health``."""

    def __init__(self, app, api_key: str, people: People | None):
        self.app, self.people = app, people
        self.expected = f"Bearer {api_key}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        port, person = scope["client"][1], None
        if self.people is not None:
            person = self.people.at(port)
            mail = scope["method"] == "PUT" and _MAIL.fullmatch(scope["path"])
            if mail and self.people.works_at(port, mail[1]):
                scope["postlab.who"] = WORKS_ON_IT
                return await self.app(scope, receive, send)
        scope["postlab.who"] = person or HERE
        if person is None and scope["path"] != "/v1/health":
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

    def __init__(
        self,
        factory: ModelFactory,
        store: Store,
        guards: Guards,
        people: People | None,
        turns: Turns,
    ):
        self.people = people
        self.factory = factory
        self.store = store
        self.guards = guards
        self.turns = turns
        self.hold = Hold()  # for a run that needs several Macs
        self._session: Session | None = None
        self.ways: Ways | None = None  # to other Macs
        self.together: Together | None = None  # the same session, if it trains with other Macs
        # A session being made: its model may have to download first, which takes minutes.
        self.loading = False
        self.replays = ReplayCache()
        # Sessions the app stopped, and why, newest last, so the renter is told rather than
        # auto-resuming. Those stopped for the battery can be resumed once jobs are taken
        # again. Kept in memory only: a restarted engine forgets (then it's a 404).
        self.stopped: OrderedDict[str, Stopped] = OrderedDict()
        # Stops the app asked for that the worker hasn't run yet. Marked as soon as the
        # request arrives, so calls already queued behind a long step fail instead of running.
        self.stopping: dict[str, Stopped] = {}
        self.on_loop: Callable[[Callable[[], None]], object] = lambda fn: fn()
        # Answers that somebody else has written meanwhile: (session, their name).
        self.not_needed: deque[tuple[str, str]] = deque(maxlen=MAX_STOPPED_REMEMBERED)
        # The answers it's writing now: the same names, since when, and how many tokens so far.
        self.writing: tuple[tuple[str | None, str | None], float, int] | None = None

    def check_not_stopped(self, session_id: str) -> None:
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

        if reason == "not_available":
            raise APIError(503, "not_available", host.NOT_AVAILABLE)

        if reason == "gave_way":
            raise APIError(409, "gave_way", _GAVE_WAY)

    def check_owner(self, who: str, session_id: str) -> None:
        """Somebody else's session doesn't exist, also with the right ID."""
        if who != HERE and self.store.owner(session_id) != who:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")

    @property
    def session(self) -> Session | None:
        return self._session

    @session.setter
    def session(self, session: Session | None) -> None:
        self._session = session
        if (team := self.together) is not None and team.session is not session:
            self.together = None
            self.on_loop(team.call_off)
            if self.people is not None:
                self.people.works_with("", ())
            if self.ways is not None:
                self.ways.keep(())
        if session is None:
            self.turns.ended()
        elif not session.request.helping:  # that keeps nobody from using this Mac
            self.turns.began(self.store.owner(session.session_id) or HERE)

    async def wait_for_turn(self, who: str) -> None:
        """Only if more than one person could want this Mac."""
        if self.people is not None and self.people.count() > 1 and self.session is None:
            await self.turns.wait(who)

    def forget_strangers(self) -> None:
        """Stops the runs of people who aren't connected any more, and deletes their data."""
        for session_id, owner in self.store.owned().items():
            if owner not in self.people:
                with contextlib.suppress(APIError):
                    self.delete(session_id, "stopped_by_host")

    @contextlib.contextmanager
    def making_way(self, helping: bool) -> Iterator[None]:
        """While a run waits for its start, what a helper writes is stopped. Not on the worker,
        which is busy writing."""
        session = self.session
        if helping or session is None or not session.request.helping:
            yield
            return
        self.stopping.setdefault(session.session_id, "gave_way")
        try:
            yield
        finally:
            self.stopping.pop(session.session_id, None)

    def _check_free(self, helping: bool = False) -> None:
        if self.session is not None and (helping or not self.session.request.helping):
            raise APIError(409, "busy", "This host is already running a session.")

    def _unload(self) -> None:
        """All of it at once: a model's parts know each other, so Python would keep them for a
        while, and others would be offered half a GB less."""
        self.session = None
        gc.collect()
        device.free_unused()

    def _give_way(self) -> None:
        """Only a helper is left here by now."""
        if self.session is not None:
            session_id = self.session.session_id
            self._unload()
            self._remember_stopped(session_id, "gave_way")
            log(event="session_unloaded", session=session_id, reason="gave_way")

    def get(self, session_id: str) -> Session:
        self.check_not_stopped(session_id)
        if self.session is None or self.session.session_id != session_id:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        self.store.touch(session_id)
        self.session.last_used = time.monotonic()
        return self.session

    def stays(self, session_id: str) -> None:
        self.get(session_id).request.helping = False
        self.turns.began(self.store.owner(session_id) or HERE)

    def optim_step(self, session_id: str, req: types.OptimStepRequest) -> types.OptimStepResponse:
        session = self.get(session_id)
        out = session.optim_step(req.adam_params, req.grad_norm)
        if req.fingerprints_of:
            out.fingerprints = [self.together.fingerprint(layers) for layers in req.fingerprints_of]
        log(
            event="train_step",
            session=session_id,
            step=session.steps_done,
            tokens=session.tokens_seen,
            loss=None if session.last_loss is None else round(session.last_loss, 6),
            memory_gb=round(device.memory_bytes() / 2**30, 3),
        )
        return out

    def _start(self, req: types.CreateSessionRequest, who: str) -> Session:
        if who != HERE and who not in self.people:  # disconnected while this waited its turn
            raise APIError(403, "not_connected", "You aren't connected with this Mac's owner.")
        self._check_free(req.helping)
        self.guards.check_power()
        host.check_model(req.base_model)
        self.guards.check_available(who == HERE)
        self.guards.check_memory(req.base_model, req.layers, who == HERE)
        self._give_way()
        self.cleanup()
        session_id = "s_" + secrets.token_hex(6)
        self.loading = True
        log(
            event="session_loading",
            base_model=req.base_model,
            owner=who or None,
            helping=req.helping,
        )
        try:
            session = Session.create(session_id, req, self.factory)
            self.guards.check_available(who == HERE)  # its owner may be back by now
        except BaseException as e:
            self._not_started()
            if isinstance(e, APIError) or not isinstance(e, Exception):
                raise
            # download or load failed: tell the renter which model and why
            raise APIError(
                422, "invalid_request", f"Could not load {req.base_model}: {type(e).__name__}: {e}"
            ) from e
        self.store.open_session(session_id, who)
        return session

    def _not_started(self) -> None:
        self.loading = False
        log(event="session_load_failed")

    def _started(self, session: Session) -> types.CreateSessionResponse:
        room_gb = self.guards.max_model_gb
        if self.store.owner(session.session_id) not in (None, "", HERE):
            room_gb = min(room_gb, self.guards.room_gb)
        session.room = room_gb * 2**30
        session.model_info["tokens_at_once"] = session.tokens_at_once()
        self.session = session
        self.loading = False
        log(
            event="session_started",
            session=session.session_id,
            base_model=session.base_model,
            owner=self.store.owner(session.session_id) or None,
            helping=session.request.helping,
        )
        return types.CreateSessionResponse(
            session_id=session.session_id, model_info=session.model_info
        )

    def may_help(self, req: types.CreateSessionRequest, who: str = HERE) -> None:
        """Before it downloads anything."""
        if self.loading:
            raise APIError(409, "busy", "This host is already running a session.")
        self._check_free(helping=True)
        self.guards.check_power()
        host.check_model(req.base_model)
        self.guards.check_available(who == HERE)
        self.guards.check_memory(req.base_model, req.layers, who == HERE)

    def offer(self, offer: types.OfferRequest) -> str | None:
        """What others can have of this Mac from now on. Whose run has to go now, if any."""
        self.guards.available, self.guards.room_gb = offer.available, offer.room_gb
        session = self.session
        if offer.available or session is None or not self.store.owner(session.session_id):
            return None
        return session.session_id

    def create(
        self, req: types.CreateSessionRequest, who: str = HERE
    ) -> types.CreateSessionResponse:
        return self._started(self._start(req, who))

    def from_state(
        self, req: types.FromStateRequest, who: str = HERE
    ) -> types.CreateSessionResponse:
        """Resume from a checkpoint. The active session may rewind to one of its own."""
        self.guards.check_power()
        before = self.store.resolve(req.path).session_id
        self.check_owner(who, before)
        if self.stopped.get(before) not in _PAUSES:
            self.check_not_stopped(before)
        ref, saved = self.store.read_request(req.path)
        if req.with_optimizer and ref.kind != "weights":  # sampler weights were saved without it
            raise APIError(
                422, "invalid_request", "with_optimizer needs a save_state path (…/weights/…)"
            )
        if self.session is None or self.session.session_id != ref.session_id:
            self._check_free()
        else:
            log(event="session_unloaded", session=ref.session_id, reason="from_state")
            self._unload()  # its files stay: the checkpoint is about to be read
        self.store.touch(ref.session_id)  # so the sweep in _start can't delete it under us
        if req.layers is not None:
            saved = {**saved, "layers": req.layers}
        session = self._start(types.CreateSessionRequest.model_validate(saved), who)
        try:
            self.store.restore(session, ref, req.with_optimizer)
        except BaseException:
            self._not_started()
            self.store.delete(session.session_id)
            raise
        return self._started(session)

    def save(self, session_id: str, kind: str, name: str) -> types.SaveWeightsResponse:
        path = self.store.save(self.get(session_id), kind, name)
        # A script saves some to sample from all the time. Its last ones usually have this name.
        last = kind != "weights" and name == "final"
        log(event="checkpoint_saved", session=session_id, kind=kind, last=last)
        if kind != "weights":  # it may now wait for Finish, and training held 2 GB more
            device.free_unused()
        save_type = "save_weights" if kind == "weights" else "save_weights_for_sampler"
        return types.SaveWeightsResponse(path=path, type=save_type)

    def delete(
        self, session_id: str, reason: StopReason | None = None
    ) -> types.DeleteSessionResponse:
        paused = self.stopped.get(session_id) in _PAUSES
        if session_id in self.stopped and not paused:  # not ``stopping``: that may be this call
            self.check_not_stopped(session_id)
        active = self.session is not None and self.session.session_id == session_id
        if active:
            self._unload()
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
        self.check_not_stopped(session_id)
        if self.session is not None and self.session.session_id == session_id:
            self._unload()
            log(event="session_unloaded", session=session_id, reason="ended")
        elif not self.store.session_dir(session_id).is_dir():
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        self.store.touch(session_id)
        return types.DeleteSessionResponse(session_id=session_id)

    def _remember_stopped(self, session_id: str, reason: Stopped) -> None:
        self.stopped[session_id] = reason
        while len(self.stopped) > MAX_STOPPED_REMEMBERED:
            self.stopped.popitem(last=False)

    def sample(self, req: types.SampleRequest, who: str = HERE) -> types.SampleResponse:
        """One prompt at a time, as programs from before 0.7 ask."""
        if not (prompt := req.prompt.to_ints()):
            raise APIError(422, "invalid_request", "prompt is empty")
        ask = types.Ask(
            prompt=prompt,
            num_samples=req.num_samples,
            sampling_params=req.sampling_params,
            prompt_logprobs=req.prompt_logprobs,
        )
        asks = types.AnswersRequest(
            model_path=req.model_path, base_model=req.base_model, asks=[ask]
        )
        return self.answer(asks, who).answers[0]

    def answer(self, req: types.AnswersRequest, who: str = HERE) -> types.AnswersResponse:
        if req.session_id is not None:
            self.check_owner(who, req.session_id)
            self.get(req.session_id)
        theirs = self.session is not None and self._is_theirs(who, self.session.session_id)
        if not theirs:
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
            self.check_owner(who, self.store.resolve(req.model_path).session_id)
            config, weights = self.store.read_adapter(req.model_path)
            if config.get("base_model_name_or_path") != session.base_model:
                raise APIError(
                    422, "invalid_request", "checkpoint does not match the loaded base model"
                )
            adapter = sampling.adapter_swapped(session, weights)

        which, began, tokens = (req.session_id, req.id), time.monotonic(), 0

        def still_wanted(writing: int) -> None:  # a stop doesn't wait for the last answer
            nonlocal tokens
            self.check_not_stopped(session.session_id)
            if which in self.not_needed:
                raise APIError(409, "not_needed", "Another Mac has written this.")
            tokens += writing
            self.writing = which, began, tokens

        try:
            with adapter:
                answers = sampling.answer(
                    session.model,
                    session.tokenizer,
                    req.asks,
                    session.answers_at_once,
                    still_wanted,
                    session.longest,
                )
        finally:
            self.writing = None
        return types.AnswersResponse(answers=answers, seconds=time.monotonic() - began)

    def drop(self, session_id: str, name: str) -> types.NotNeededResponse:
        """Another Mac was faster. Not on the worker, which is busy writing."""
        self.not_needed.append((session_id, name))
        rate = None
        if (now := self.writing) is not None and now[0] == (session_id, name):
            rate = now[2] / max(time.monotonic() - now[1], 1e-3)
        return types.NotNeededResponse(tokens_per_s=rate)

    def _is_theirs(self, who: str, session_id: str) -> bool:
        return who == HERE or self.store.owner(session_id) == who

    def info(self, who: str = HERE) -> types.InfoResponse:
        session = self.session
        helping = session is not None and session.request.helping
        return types.InfoResponse(
            **host.host_info(),
            engine=f"torch {torch.__version__}",
            busy=self.hold.on or (not helping and (self.loading or session is not None)),
            on_battery=self.guards.on_battery(),
            only_on_power=self.guards.only_on_power,
            battery_low=self.guards.battery_low(),
            available=who == HERE or self.guards.available,
            max_model_gb=self.guards.max_model_gb,
            version=__version__,
            yours=session is not None and self.store.owner(session.session_id) == who,
            helping=helping,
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
        self._unload()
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
    people: People | None = None,
    turns: Turns | None = None,
    download: Callable[[str], object] = lambda _: None,
    ways: Ways | None = None,
) -> FastAPI:
    """The engine's app. ``people``: who may use this Mac over the network, until then nobody;
    without it, whoever has the key. ``guards`` defaults to no memory estimate and no battery rule;
    ``python -m postlab.engine`` passes the real ones. ``download`` fetches a model ahead."""
    if not api_key:
        raise ValueError("api_key must not be empty")
    state = EngineState(factory, Store(sessions_dir), guards or Guards(), people, turns or Turns())
    state.ways = ways
    post = Post(ways)
    doing: OrderedDict[str, asyncio.Task] = OrderedDict()  # work with other Macs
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
            device.free_unused()
            message = "The host's GPU gave up, most likely because its memory was full."
            raise APIError(500, "gpu_failed", message) from e

    forgetting: set[asyncio.Task] = set()

    async def once(request: Request, scope: str, fn, *args):
        """Run a mutating call at most once per Idempotency-Key."""
        key = request.headers.get("idempotency-key")
        route = f"{request.method} {request.url.path}"
        scope = f"{who(request)}/{scope}"  # nobody gets the answer to another person's call
        return await run(state.replays.run, key, scope, route, lambda: fn(*args))

    def who(request: Request) -> str:
        return request.scope["postlab.who"]

    def ticket_of(request: Request) -> str | None:
        return request.headers.get(types.TICKET)

    def owner_only(request: Request, session_id: str) -> str:
        """For every call about one session."""
        state.check_owner(who(request), session_id)
        return session_id

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        state.on_loop = asyncio.get_running_loop().call_soon_threadsafe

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
        await post.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(LimitBody)  # inner: runs after the key check
    app.add_middleware(RequireKey, api_key=api_key, people=people)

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
    async def info(request: Request) -> types.InfoResponse:
        # Not on the worker: it only reads, and must answer while a long step runs.
        return await asyncio.to_thread(state.info, who(request))

    @api.put("/people")
    async def set_people(request: Request, req: types.PeopleRequest) -> dict[str, bool]:
        """From the app: every Mac that may use this one, with its person. Whoever is gone from it
        is cut off at once; their run stops after the step it's in, and their data is deleted."""
        if people is None or who(request) != HERE:
            raise StarletteHTTPException(404)
        people.set(req.macs)
        strangers = [sid for sid, owner in state.store.owned().items() if owner not in people]
        state.stopping.update(dict.fromkeys(strangers, "stopped_by_host"))

        async def forget() -> None:
            try:
                await run(state.forget_strangers)
            finally:
                for sid in strangers:
                    state.stopping.pop(sid, None)

        task = asyncio.create_task(forget())
        forgetting.add(task)
        task.add_done_callback(forgetting.discard)
        return {"ok": True}

    @api.put("/offer")
    async def offer(request: Request, req: types.OfferRequest) -> types.Ok:
        """From the app: whether others can use this Mac now, and how much of its memory. If not,
        somebody's run stops after the group of examples that it's computing."""
        if who(request) != HERE:
            raise StarletteHTTPException(404)
        if (sid := state.offer(req)) is not None and sid not in state.stopping:
            state.stopping[sid] = "not_available"  # so what's queued for it fails instead
            if state.together is not None:
                state.together.call_off()

            async def stop() -> None:
                try:
                    with contextlib.suppress(APIError):  # it has ended by itself
                        await run(state.delete, sid, "not_available")
                finally:
                    state.stopping.pop(sid, None)

            task = asyncio.create_task(stop())
            forgetting.add(task)
            task.add_done_callback(forgetting.discard)
        return types.Ok(ok=True)

    @api.post("/measure")
    async def measure(request: Request) -> types.MeasureResponse:
        """How fast this Mac is now, before a model is shared out."""
        state.guards.check_available(who(request) == HERE)
        if state.session is not None and not state.session.request.helping:
            raise APIError(409, "busy", "This host is already running a session.")
        state.hold.check(who(request), None)
        return types.MeasureResponse(speed=await run(device.speed))

    @api.put("/hold")
    async def hold(request: Request) -> types.Ok:
        """Nobody else gets this Mac for a moment. Asked again, the moment begins again."""
        person, ticket = who(request), ticket_of(request)
        if ticket is None:
            raise APIError(422, "invalid_request", f"It needs a {types.TICKET} header.")
        await state.wait_for_turn(person)
        if state.loading or (state.session is not None and not state.session.request.helping):
            raise APIError(409, "busy", "This host is already running a session.")
        state.guards.check_power()
        state.guards.check_available(person == HERE)
        state.hold.take(person, ticket)
        return types.Ok(ok=True)

    @api.delete("/hold")
    async def let_go(request: Request) -> types.Ok:
        state.hold.let_go(who(request), ticket_of(request))
        return types.Ok(ok=True)

    @contextlib.contextmanager
    def taking(request: Request) -> Iterator[None]:
        """This Mac for a session: it may be kept for another run. If it's kept for this one, that's
        over once the session is there, or isn't coming."""
        person, ticket = who(request), ticket_of(request)
        state.hold.check(person, ticket)
        try:
            yield
        finally:
            state.hold.let_go(person, ticket)

    @api.post("/sessions")
    async def create_session(
        request: Request, req: types.CreateSessionRequest
    ) -> types.CreateSessionResponse:
        if req.helping:
            await asyncio.to_thread(state.may_help, req, who(request))
            # Minutes, the first time. Until it's loaded, this Mac is as free as before.
            await asyncio.to_thread(download, req.base_model)
        else:
            await state.wait_for_turn(who(request))
        with taking(request), state.making_way(req.helping):
            return await once(request, _GLOBAL, state.create, req, who(request))

    @api.post("/sessions/from_state")
    async def from_state(
        request: Request, req: types.FromStateRequest
    ) -> types.CreateSessionResponse:
        await state.wait_for_turn(who(request))
        with taking(request), state.making_way(helping=False):
            return await once(request, _GLOBAL, state.from_state, req, who(request))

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
        owner_only(request, session_id)
        if reason is not None and who(request) != HERE:
            raise APIError(422, "invalid_request", "Only this Mac's app gives a reason.")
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
        sid = owner_only(request, session_id)
        return await once(request, sid, state.save, sid, "weights", req.name)

    @api.post("/sessions/{session_id}/save_weights_for_sampler")
    async def save_weights_for_sampler(
        request: Request, session_id: str, req: types.SaveRequest
    ) -> types.SaveWeightsResponse:
        sid = owner_only(request, session_id)
        return await once(request, sid, state.save, sid, "sampler_weights", req.name)

    @api.get("/weights/archive")
    async def archive(path: str, request: Request) -> Response:
        owner_only(request, state.store.resolve(path).session_id)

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

    # A state on its way to or from another Mac. Not on the worker: it's only files, and a run that
    # goes on meanwhile isn't held up.

    @api.get("/states")
    async def state_about(path: str, request: Request) -> types.StateAbout:
        owner_only(request, state.store.resolve(path).session_id)
        return await asyncio.to_thread(states.about, state.store, path)

    @api.get("/states/file")
    async def state_file(path: str, name: str, request: Request) -> FileResponse:
        owner_only(request, state.store.resolve(path).session_id)
        state.keep_alive(path)
        return FileResponse(states.file_of(state.store, path, name))

    @api.post("/states")
    async def state_expect(request: Request, req: types.StateAbout) -> types.SaveWeightsResponse:
        if who(request) != HERE and who(request) not in people:
            raise APIError(403, "not_connected", "You aren't connected with this Mac's owner.")
        path = await asyncio.to_thread(states.expect, state.store, req, who(request))
        return types.SaveWeightsResponse(path=path)

    @api.put("/states/piece")
    async def state_piece(path: str, name: str, offset: int, request: Request) -> types.Ok:
        owner_only(request, state.store.resolve(path).session_id)
        data = await request.body()
        await asyncio.to_thread(states.piece, state.store, path, name, offset, data)
        return types.Ok(ok=True)

    @api.post("/states/done")
    async def state_done(path: str, request: Request) -> types.SaveWeightsResponse:
        owner_only(request, state.store.resolve(path).session_id)
        done = await asyncio.to_thread(states.arrived, state.store, path)
        return types.SaveWeightsResponse(path=done)

    @api.delete("/states")
    async def state_delete(path: str, request: Request) -> types.Ok:
        owner_only(request, state.store.resolve(path).session_id)
        await asyncio.to_thread(state.store.delete_state, path)
        return types.Ok(ok=True)

    @api.post("/sample")
    async def sample(request: Request, req: types.SampleRequest) -> types.SampleResponse:
        return await once(request, _GLOBAL, state.sample, req, who(request))

    @api.post("/answers")
    async def answers(request: Request, req: types.AnswersRequest) -> types.AnswersResponse:
        return await once(request, _GLOBAL, state.answer, req, who(request))

    @api.delete("/sessions/{session_id}/answers/{name}")
    async def not_needed(request: Request, session_id: str, name: str) -> types.NotNeededResponse:
        return state.drop(owner_only(request, session_id), name)

    @api.post("/sessions/{session_id}/forward")
    async def forward(
        request: Request, session_id: str, req: types.ForwardBackwardRequest
    ) -> types.ForwardBackwardOutput:
        owner_only(request, session_id)
        return await run(
            lambda: state.get(session_id).forward(req.data, req.loss_fn, req.loss_fn_config)
        )

    @api.post("/sessions/{session_id}/forward_backward")
    async def forward_backward(
        request: Request, session_id: str, req: types.ForwardBackwardRequest
    ) -> types.ForwardBackwardOutput:
        owner_only(request, session_id)
        return await once(
            request,
            session_id,
            lambda: state.get(session_id).forward_backward(
                req.data, req.loss_fn, req.loss_fn_config
            ),
        )

    @api.post("/sessions/{session_id}/optim_step")
    async def optim_step(
        request: Request, session_id: str, req: types.OptimStepRequest
    ) -> types.OptimStepResponse:
        owner_only(request, session_id)
        return await once(request, session_id, state.optim_step, session_id, req)

    @api.post("/sessions/{session_id}/stays")
    async def stays(request: Request, session_id: str) -> types.Ok:
        """It helped a run whose own Mac is gone. Now it's that Mac, and gives way no more."""
        owner_only(request, session_id)
        await run(state.stays, session_id)
        return types.Ok(ok=True)

    # With other Macs. What waits for them waits here, and not on the worker, which goes on with
    # another group meanwhile.

    def together(request: Request, session_id: str) -> Together:
        owner_only(request, session_id)
        session = state.get(session_id)
        if state.together is None or state.together.session is not session:
            state.together = Together(session, on_worker_for(session_id), post)
        return state.together

    def on_worker_for(session_id: str):
        async def on_worker(fn, *args):
            def work():
                state.get(session_id)  # it may have been stopped while this waited
                return fn(*args)

            return await run(work)

        return on_worker

    async def once_only(request: Request, team: Together, work: Coroutine[Any, Any, Any]) -> Any:
        """Like ``once``, for work that isn't all on the worker: asked again, it's the same."""
        scope = f"{who(request)}/{team.session.session_id}"
        key = f"{scope}/{request.headers.get('idempotency-key') or secrets.token_hex(8)}"
        if key in doing:
            work.close()
        else:
            doing[key] = team.start(work)
            while len(doing) > KEPT_WORK and next(iter(doing.values())).done():
                doing.popitem(last=False)
        try:
            return await asyncio.shield(doing[key])
        except asyncio.CancelledError:
            if doing[key].cancelled():
                state.get(team.session.session_id)  # says why, if the run is gone from here
                raise CalledOff from None
            raise

    @api.put("/sessions/{session_id}/team")
    async def works_with(
        request: Request, session_id: str, req: types.TeamRequest
    ) -> types.TeamResponse:
        """Who else trains this run. They can hand over their work from now on."""
        together(request, session_id)
        if people is not None:
            people.works_with(session_id, req.macs)
        if ways is None:
            return types.TeamResponse(addresses=[])
        ways.keep(req.macs)
        return types.TeamResponse(addresses=ways.addresses())

    @api.post("/sessions/{session_id}/reach")
    async def reach(
        request: Request, session_id: str, req: types.ReachRequest
    ) -> types.ReachResponse:
        """Whether there's a direct way to those, and how fast it is."""
        owner_only(request, session_id)
        return types.ReachResponse(bytes_per_s=[await post.reach(to) for to in req.to])

    @api.post("/sessions/{session_id}/part")
    async def part(request: Request, session_id: str, req: types.PartRequest) -> types.PartResponse:
        team = together(request, session_id)
        return await once_only(request, team, team.part(req))

    @api.post("/sessions/{session_id}/settle")
    async def settle(request: Request, session_id: str, req: types.SettleRequest) -> types.Ok:
        team = together(request, session_id)
        await run(team.settle, req.groups)
        return types.Ok(ok=True)

    @api.post("/sessions/{session_id}/start_over")
    async def start_over(request: Request, session_id: str) -> types.Ok:
        team = together(request, session_id)
        team.call_off()
        await run(team.start_over)
        return types.Ok(ok=True)

    @api.post("/sessions/{session_id}/add_up")
    async def add_up(
        request: Request, session_id: str, req: types.AddUpRequest
    ) -> types.AddUpResponse:
        team = together(request, session_id)
        return await once_only(request, team, team.add_up(req))

    @api.post("/sessions/{session_id}/copy")
    async def copy(request: Request, session_id: str, req: types.CopyRequest) -> types.Ok:
        team = together(request, session_id)
        return await once_only(request, team, team.copy(req))

    @api.put("/sessions/{session_id}/mail/{name}")
    async def mail(request: Request, session_id: str, name: str) -> types.Ok:
        """From another Mac of the run."""
        if who(request) != WORKS_ON_IT:
            owner_only(request, session_id)
        if (team := state.together) is None or team.session.session_id != session_id:
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        if name != REACH:
            team.mailbox.put(name, await request.body())
        return types.Ok(ok=True)

    app.include_router(api)
    app.state.engine = state
    return app
