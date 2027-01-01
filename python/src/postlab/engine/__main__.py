"""Run the engine.

``python -m postlab.engine --key-file <path> [--port 8790] [--max-model-gb N]
[--only-on-power] [--identity-file <path> [--relay public] [--connections]] [--parent-pid N]``

Listens on 127.0.0.1 only. Prints ``{"event":"engine_ready","port":N,"addresses":[...]}`` on
stdout once it accepts connections. ``--port 0`` picks a free port.

``--identity-file`` also makes it reachable over iroh (SPEC-tunnel), and prints
``{"event":"network","endpoint_id":...,"online":...,"relay":...,"addresses":[...]}`` at the start
and whenever that changes. With ``--connections`` only the Macs that ``PUT /v1/people`` names may
use it over iroh, so nobody can until that was called.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import uvicorn

from postlab import __version__
from postlab._bind import bind
from postlab._keys import read_identity, read_key
from postlab._parent import watch_parent
from postlab.engine import guards
from postlab.engine.app import create_app, log
from postlab.engine.checkpoints import default_root
from postlab.engine.session import download
from postlab.engine.turns import Turns
from postlab.tunnel.people import People


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, port: int, host=None):
        super().__init__(config)
        self._host = host
        self._port = port

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        log(
            event="engine_ready",
            port=self._port,
            addresses=["127.0.0.1"],
            version=__version__,
            pid=os.getpid(),
        )
        if self._host:
            self._host.start()

    async def shutdown(self, sockets=None) -> None:
        if self._host:
            await asyncio.to_thread(self._host.stop)
        if (team := self.config.app.state.engine.together) is not None:
            team.call_off()  # else it waits for mail that nobody can bring any more
        await super().shutdown(sockets=sockets)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m postlab.engine")
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--max-model-gb", type=float, default=None, help="default: 75%% of RAM")
    ap.add_argument("--only-on-power", action="store_true", help="refuse new jobs on battery")
    ap.add_argument("--identity-file", type=Path, help="be reachable over iroh as this identity")
    ap.add_argument("--relay", default="public", help='"public", "off", or relay URLs')
    ap.add_argument("--connections", action="store_true", help="only for connected people")
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)

    key = read_key(args.key_file)
    identity = read_identity(args.identity_file) if args.identity_file else None
    if args.parent_pid is not None:
        watch_parent(args.parent_pid, lambda: log(event="engine_exit", reason="parent_gone"))

    sock = bind("127.0.0.1", args.port)
    port = sock.getsockname()[1]

    engine_guards = guards.Guards(
        max_model_gb=args.max_model_gb or guards.default_max_model_gb(),
        only_on_power=args.only_on_power,
        battery_percent=guards.battery_percent,
        model_bytes=guards.hf_model_bytes,
        part_bytes=guards.part_bytes,
    )
    people = People() if args.connections else None
    ways = None
    if identity is not None:
        from postlab.tunnel.ways import Ways  # imports iroh

        ways = Ways()
    root = default_root()
    turns = Turns(root.with_name("used.json"))
    app = create_app(
        key,
        sessions_dir=root,
        guards=engine_guards,
        people=people,
        turns=turns,
        download=download,
        ways=ways,
    )
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    host = None
    if identity is not None:
        from postlab.tunnel.host import Host  # imports iroh

        host = Host(
            identity,
            port,
            args.relay,
            on_network=lambda **state: log(event="network", **state),
            people=people,
            ways=ways,
        )
    _Server(config, port, host).run(sockets=[sock])


if __name__ == "__main__":
    sys.exit(main())
