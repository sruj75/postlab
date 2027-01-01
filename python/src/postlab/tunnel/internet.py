"""Which network this Mac is on. iroh notices a new one by itself, but late."""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator

import iroh

from postlab.tunnel.streams import ERRORS

LOOK_S = 2.0


def routes() -> tuple[str, ...]:
    """This Mac's own addresses towards the internet, or nothing without a network. Connecting a
    UDP socket only picks a route: it sends nothing."""
    found = []
    for family, somewhere in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")):
        with contextlib.suppress(OSError), socket.socket(family, socket.SOCK_DGRAM) as s:
            s.connect((somewhere, 9))
            found.append(s.getsockname()[0])
    # macOS always has link-local routes, through interfaces of its own that lead nowhere.
    return tuple(a for a in found if not a.startswith(("fe80:", "169.254.", "127.", "::1")))


async def watch(ep: iroh.Endpoint) -> AsyncIterator[tuple[str, ...]]:
    """The routes, every time they're looked at. When they changed, iroh knows it by then, so it
    reconnects now."""
    before = routes()
    while True:
        await asyncio.sleep(LOOK_S)
        if (now := routes()) != before:
            before = now
            with contextlib.suppress(*ERRORS):
                await ep.network_change()
        yield now
