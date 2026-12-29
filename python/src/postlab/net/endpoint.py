"""iroh endpoints, and the one event loop they all run on."""

from __future__ import annotations

import asyncio
import functools
import resource
import threading
from collections.abc import Coroutine, Sequence
from concurrent.futures import Future
from typing import Any

import iroh
from iroh import iroh_ffi

ALPN = b"postlab/http/1"
IDENTITY_BYTES = 32
OPEN_FILES = 4096


@functools.cache
def _loop() -> asyncio.AbstractEventLoop:
    """iroh calls back into one loop per process, so the package keeps its own, on a thread."""
    loop = asyncio.new_event_loop()
    iroh_ffi.uniffi_set_default_event_loop(loop)
    threading.Thread(target=loop.run_forever, daemon=True, name="postlab-net").start()
    return loop


def run(coro: Coroutine[Any, Any, Any]) -> Future:
    """Run on the network loop from any other thread."""
    return asyncio.run_coroutine_threadsafe(coro, _loop())


def new_identity() -> bytes:
    return iroh.SecretKey.generate().to_bytes()


def allow_many_files() -> None:
    """macOS gives an app 256 open files. Each Mac we're connected with takes two."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = OPEN_FILES if hard == resource.RLIM_INFINITY else min(OPEN_FILES, hard)
    if soft < wanted:
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))


async def bind(
    identity: bytes | None = None,
    relay: str = "public",
    alpns: Sequence[bytes] = (),
    at: str | None = None,
) -> iroh.Endpoint:
    """``relay``: "public" (iroh's), "off" (no relay and no lookup: direct addresses only), or
    comma-separated relay URLs. Without ``identity``, a new one is made.
    ``alpns``: what others may connect to this one for. ``at``: a fixed address."""
    options: dict[str, Any] = {
        "preset": iroh.preset_minimal() if relay == "off" else iroh.preset_n0(),
        "alpns": list(alpns),
    }
    if at is not None:
        options["bind_addr"] = at
    if identity is not None:
        options["secret_key"] = identity
    if relay not in ("public", "off"):
        options["relay_mode"] = iroh.RelayMode.custom_from_urls(relay.split(","))
    return await iroh.Endpoint.bind(iroh.EndpointOptions(**options))
