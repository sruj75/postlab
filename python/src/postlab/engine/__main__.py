"""Run the engine: ``python -m postlab.engine --key-file <path> [--port 8790] [--parent-pid N]``.

Prints ``{"event":"engine_ready","port":N,...}`` on stdout once it accepts connections, so the
app can start a job without guessing. ``--port 0`` picks a free port.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
from pathlib import Path

import uvicorn

from postlab import __version__
from postlab._keys import read_key
from postlab._parent import watch_parent
from postlab.engine.app import create_app, log
from postlab.engine.checkpoints import default_root

LOCALHOST = "127.0.0.1"


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, port: int):
        super().__init__(config)
        self._port = port

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        log(event="engine_ready", port=self._port, version=__version__, pid=os.getpid())


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m postlab.engine")
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)

    key = read_key(args.key_file)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid, lambda: log(event="engine_exit", reason="parent_gone"))

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((LOCALHOST, args.port))
    port = sock.getsockname()[1]

    config = uvicorn.Config(
        create_app(key, sessions_dir=default_root()), log_level="warning", access_log=False
    )
    _Server(config, port).run(sockets=[sock])


if __name__ == "__main__":
    sys.exit(main())
