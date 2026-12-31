"""One iroh stream carries one local TCP connection, byte for byte."""

from __future__ import annotations

import asyncio
import contextlib

import iroh

CHUNK = 256 * 1024
ERRORS = (iroh.IrohError, OSError, asyncio.TimeoutError)


async def pump(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    bi: iroh.BiStream,
    *,
    answers: str,
    head: bytes = b"",
) -> None:
    """Copy both ways until the side that answers ("peer" or "local") is done. The asking side
    may finish first. On any error both ends are cut off, so nobody mistakes it for a clean end.
    ``head``: bytes already read from the peer."""
    send, recv = bi.send(), bi.recv()

    async def to_peer() -> None:
        while data := await reader.read(CHUNK):
            await send.write_all(data)
        await send.finish()

    async def to_local() -> None:
        data = head or await recv.read(CHUNK)
        while data:
            writer.write(data)
            await writer.drain()
            data = await recv.read(CHUNK)
        writer.write_eof()

    ask, answer = asyncio.create_task(to_peer()), asyncio.create_task(to_local())
    if answers == "local":
        ask, answer = answer, ask
    clean = False
    try:
        await asyncio.wait({ask, answer}, return_when=asyncio.FIRST_COMPLETED)
        if not answer.done():
            ask.result()  # raises if asking failed
            await answer
        answer.result()
        clean = True
    except ERRORS:
        pass
    finally:
        for task in (ask, answer):
            task.cancel()
        await asyncio.gather(ask, answer, return_exceptions=True)
        if clean:
            writer.close()
        else:
            try:
                await cut(bi)
            finally:  # last, so nothing is awaited once the local port is free again
                writer.transport.abort()


async def cut(bi: iroh.BiStream) -> None:
    with contextlib.suppress(iroh.IrohError):
        await bi.send().reset(1)
    with contextlib.suppress(iroh.IrohError):
        await bi.recv().stop(1)
