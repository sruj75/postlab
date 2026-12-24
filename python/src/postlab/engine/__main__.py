"""Run the engine.

``python -m postlab.engine --key-file <path> [--port 8790] [--max-model-gb N]
[--only-on-power] [--bind-lan] [--parent-pid N]``

Listens on 127.0.0.1 plus this Mac's Tailscale address (100.64.0.0/10), or on every
interface with ``--bind-lan``. Prints ``{"event":"engine_ready","port":N,"addresses":[...]}``
on stdout once it accepts connections. ``--port 0`` picks a free port.
"""

from __future__ import annotations

import argparse
import errno
import os
import socket
import sys
from pathlib import Path

import uvicorn

from postlab import __version__
from postlab._keys import read_key
from postlab._parent import watch_parent
from postlab.engine import guards
from postlab.engine.app import create_app, log
from postlab.engine.checkpoints import default_root


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, port: int, addresses: list[str]):
        super().__init__(config)
        self._port = port
        self._addresses = addresses

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        log(
            event="engine_ready",
            port=self._port,
            addresses=self._addresses,
            version=__version__,
            pid=os.getpid(),
        )


def _bind(address: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((address, port))
    except OSError as e:
        sock.close()
        if e.errno == errno.EADDRINUSE:
            # The app shows the last stderr line; make it one a person can act on.
            sys.exit(
                f"Port {port} is already in use by another app. Quit that app, then try again."
            )
        raise
    return sock


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m postlab.engine")
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--max-model-gb", type=float, default=None, help="default: 75%% of RAM")
    ap.add_argument("--only-on-power", action="store_true", help="refuse new jobs on battery")
    ap.add_argument("--bind-lan", action="store_true", help="listen on every interface")
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)

    key = read_key(args.key_file)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid, lambda: log(event="engine_exit", reason="parent_gone"))

    addresses = guards.listen_addresses(guards.interface_addresses(), bind_lan=args.bind_lan)
    first = _bind(addresses[0], args.port)
    port = first.getsockname()[1]
    sockets = [first] + [_bind(a, port) for a in addresses[1:]]

    engine_guards = guards.Guards(
        max_model_gb=args.max_model_gb or guards.default_max_model_gb(),
        only_on_power=args.only_on_power,
        battery_percent=guards.battery_percent,
        model_bytes=guards.hf_model_bytes,
    )
    app = create_app(key, sessions_dir=default_root(), guards=engine_guards)
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    _Server(config, port, addresses).run(sockets=sockets)


if __name__ == "__main__":
    sys.exit(main())
