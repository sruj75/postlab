"""Exit when the app that launched us is gone, so no Python process is left behind.

The app's pid is passed explicitly because the direct parent may be a launcher in between
(dev mode runs app -> uv -> python). We also exit if we were orphaned (reparented to launchd),
which happens when that launcher is killed.
"""

import os
import threading
import time
from collections.abc import Callable


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by someone else
        return True
    return True


def watch_parent(pid: int, on_exit: Callable[[], None] | None = None, interval: float = 1.0):
    def loop() -> None:
        while True:
            if not _alive(pid) or os.getppid() == 1:
                try:
                    if on_exit:
                        on_exit()  # logs a line: fails with BrokenPipeError if the app crashed
                finally:
                    os._exit(0)
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="postlab-parent-watch").start()
