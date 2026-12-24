"""The real engine with an iroh endpoint in the same process, as SPEC-network wants it."""

import asyncio
import socket
import sys
import threading
import time

import tunnel

from postlab.engine.__main__ import main

port = int(sys.argv[sys.argv.index("--port") + 1])
local = "--local" in sys.argv


def run():
    while True:  # wait for the engine to accept
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.05)
    asyncio.run(tunnel.host(port, local))


threading.Thread(target=run, daemon=True).start()
main([a for a in sys.argv[1:] if a != "--local"])
