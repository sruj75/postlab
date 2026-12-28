"""A localhost port for one of the app's helpers."""

import errno
import socket
import sys


def bind(address: str, port: int) -> socket.socket:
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
