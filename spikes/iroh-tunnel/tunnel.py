"""Throwaway spike (SPEC-network: Spike first): bytes between a local TCP socket and an iroh stream."""

import asyncio
import json
import signal
import sys
import time

import iroh
from iroh import iroh_ffi

ALPN = b"postlab/http/1"
CHUNK = 256 * 1024


def say(**kw):
    print(json.dumps(kw), flush=True)


async def bind(local: bool, alpns=()):
    """local: no relay, no lookup. Otherwise iroh's public relays and lookup server."""
    iroh_ffi.uniffi_set_default_event_loop(asyncio.get_running_loop())
    preset = iroh.preset_minimal() if local else iroh.preset_n0()
    return await iroh.Endpoint.bind(iroh.EndpointOptions(preset=preset, alpns=list(alpns)))


async def pump(reader, writer, bi):
    async def up():
        send = bi.send()
        while data := await reader.read(CHUNK):
            await send.write_all(data)
        await send.finish()

    async def down():
        recv = bi.recv()
        while data := await recv.read(CHUNK):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()

    tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
    try:
        await asyncio.gather(*tasks)
    except (iroh.IrohError, OSError) as e:
        print("pump:", type(e).__name__, str(e)[:120], file=sys.stderr, flush=True)
    finally:
        for t in tasks:
            t.cancel()
        writer.close()


async def host(port: int, local: bool):
    ep = await bind(local, [ALPN])
    if not local:
        await asyncio.wait_for(ep.online(), 30)
    addr = ep.addr()
    say(event="host_up", id=str(ep.id()), addrs=addr.direct_addresses(), relay=addr.relay_url())

    async def stream(bi):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        await pump(reader, writer, bi)

    async def serve(incoming):
        try:
            conn = await (await incoming.accept()).connect()
            while True:
                asyncio.ensure_future(stream(await conn.accept_bi()))
        except iroh.IrohError as e:
            print("host conn ended:", str(e)[:120], file=sys.stderr, flush=True)

    while (incoming := await ep.accept_next()) is not None:
        asyncio.ensure_future(serve(incoming))


async def link(host_id: str, addrs: list[str], local: bool):
    ep = await bind(local)
    target = iroh.EndpointAddr(iroh.EndpointId.from_string(host_id), None, addrs)
    lock, state = asyncio.Lock(), {"conn": None}

    async def conn():
        async with lock:
            c = state["conn"]
            if c is None or c.close_reason() is not None:
                t = time.monotonic()
                c = state["conn"] = await asyncio.wait_for(ep.connect(target, ALPN), 20)
                say(event="connected", ms=round((time.monotonic() - t) * 1000))
            return c

    async def client(reader, writer):
        try:
            bi = await (await conn()).open_bi()
        except (iroh.IrohError, TimeoutError) as e:
            say(event="dial_failed", error=str(e)[:160])
            writer.close()
            return
        await pump(reader, writer, bi)

    def kill():
        if state["conn"]:
            state["conn"].close(0, b"spike")
            say(event="killed")

    def paths():
        if state["conn"]:
            say(event="paths", paths=[
                {"relay": p.is_relay, "selected": p.is_selected, "rtt_ms": p.rtt_ms}
                for p in state["conn"].paths()])

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, kill)
    loop.add_signal_handler(signal.SIGUSR2, paths)
    server = await asyncio.start_server(client, "127.0.0.1", 0)
    say(event="link_up", port=server.sockets[0].getsockname()[1])
    await server.serve_forever()


if __name__ == "__main__":
    # tunnel.py host <port> [--local] | tunnel.py link <id> <addr,addr|-> [--local]
    local = "--local" in sys.argv
    if sys.argv[1] == "host":
        asyncio.run(host(int(sys.argv[2]), local))
    else:
        asyncio.run(link(sys.argv[2], [a for a in sys.argv[3].split(",") if a != "-"], local))
