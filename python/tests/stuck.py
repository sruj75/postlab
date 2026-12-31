"""Ends a test that hangs, and says what everybody was waiting for: ``--stuck-after 240``.
pytest's own list ends after 100 threads, and doesn't look into event loops."""

import asyncio
import gc
import os
import sys
import threading
import traceback


def _short(file, line, name):
    return f"{os.path.basename(file)}:{line} {name}"


def _threads():
    names = {t.ident: t.name for t in threading.enumerate()}
    for ident, frame in sys._current_frames().items():
        stack = [_short(s.filename, s.lineno, s.name) for s in traceback.extract_stack(frame)]
        if not stack[-1].endswith(" _worker"):  # it has nothing to do
            yield names.get(ident, "?"), stack[-15:]


def _tasks():
    for loop in gc.get_objects():
        if isinstance(loop, asyncio.BaseEventLoop) and loop.is_running():
            for task in asyncio.all_tasks(loop):
                stack, coro = [], task.get_coro()
                while (frame := getattr(coro, "cr_frame", None)) is not None:
                    stack.append(_short(frame.f_code.co_filename, frame.f_lineno, coro.__name__))
                    coro = coro.cr_await
                yield f"task in loop {id(loop):x}", stack


class Watch:
    def __init__(self, seconds):
        self.seconds, self.out = seconds, os.dup(2)  # pytest keeps what tests print

    def __call__(self, test):
        """Call ``cancel`` on what this gives when the test is over."""
        timer = threading.Timer(self.seconds, self._end, [test])
        timer.daemon = True
        timer.start()
        return timer

    def _end(self, test):
        try:
            with open(self.out, "w") as out:
                print(f"\nSTUCK for {self.seconds} s: {test}", file=out)
                for who, stack in [*_threads(), *_tasks()]:
                    print(f"  {who}: {' > '.join(stack)}", file=out, flush=True)
        finally:
            os._exit(1)
