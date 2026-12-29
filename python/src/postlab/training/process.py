"""A process that belongs to a folder on this Mac, and to no terminal: a run, or an endpoint."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from postlab import _connect


def rent_dir() -> Path:
    """PostLab's folder for what this Mac borrows. The app's jobs are there too."""
    return _connect.folder() / "rent"


def write_json(path: Path, content: Any) -> None:
    path.with_suffix(".tmp").write_text(json.dumps(content, indent=2))
    os.replace(path.with_suffix(".tmp"), path)


def lock(folder: Path) -> int | None:
    """Held by the folder's process for as long as it lives. None: it's alive, and has it."""
    fd = os.open(folder / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def is_alive(folder: Path) -> bool:
    if (fd := lock(folder)) is None:
        return True
    os.close(fd)
    return False


def start(module: str, folder: Path, held: int, env: dict[str, str] | None = None) -> None:
    """``held`` is the folder's lock, which the process takes over."""
    with (folder / "run.log").open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", module, str(folder)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env={**os.environ, **(env or {})},
            pass_fds=[held],
            start_new_session=True,
        )
    # A notebook lives on after this. Unless it waits, a run that died would look alive.
    threading.Thread(target=process.wait, daemon=True).start()
    (folder / "pid").write_text(str(process.pid))
    (folder / "python").write_text(sys.executable)  # for **Continue** in the app


def stop(folder: Path) -> None:
    """Asks it to end. Only ever a process of ours: its lock says that it's still that one."""
    if is_alive(folder):
        with contextlib.suppress(OSError, ValueError):
            os.kill(int((folder / "pid").read_text()), signal.SIGTERM)
