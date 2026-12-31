"""A run's own log, on a disk that's full."""

import errno
from types import SimpleNamespace

from postlab.logfile import LogFile


def disk_full(*_):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_what_doesnt_fit_is_written_with_a_later_line(tmp_path):
    log = LogFile(tmp_path / "progress.jsonl")
    write, full = log.file.write, [True]
    file = SimpleNamespace(write=lambda d: disk_full() if full[0] else write(d[:3]), close=int)
    log.file = file
    log.add("one")
    full[0] = False
    log.add("two")
    assert (tmp_path / "progress.jsonl").read_text() == "one\ntwo\n"  # nothing lost or cut
