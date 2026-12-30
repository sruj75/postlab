"""A script's timeline, in the format that Perfetto and Chrome open: where the time of each step
went. From the files of its runs, so it's there for old ones too."""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from postlab.gateway.runs import Run

PARTS = {
    "writing_s": "Writing answers",
    "mac_s": "Training",
    "sending_s": "Sending",
    "script_s": "Your script",
}


def _events(folder: Path) -> list[dict[str, Any]]:
    found = []
    with contextlib.suppress(OSError):
        for line in (folder / "progress.jsonl").read_text().splitlines():
            with contextlib.suppress(ValueError):  # cut short: a full disk
                found.append(json.loads(line))
    return found


def of(runs: list[Run]) -> str:
    out: list[dict[str, Any]] = []
    for n, folder in enumerate(sorted({r.home for r in runs if r.home is not None}), start=1):
        try:
            about = json.loads((folder / "job.json").read_text())
            began = datetime.fromisoformat(about["created_at"]).timestamp()
        except (OSError, ValueError, KeyError):  # it only holds states
            continue
        name = f"{about.get('name') or about.get('run_id')} ({about.get('base_model')})"
        out.append({"ph": "M", "name": "process_name", "pid": n, "args": {"name": name}})
        for row, title in enumerate(PARTS.values(), start=1):
            args = {"name": title}
            out.append({"ph": "M", "name": "thread_name", "pid": n, "tid": row, "args": args})
        for event in _events(folder):
            if event["event"] == "step":
                out += _step(event, n, began)
    return json.dumps({"traceEvents": out, "displayTimeUnit": "ms"})


def _step(event: dict[str, Any], pid: int, began: float) -> list[dict[str, Any]]:
    """One after another, up to when the step was done."""
    spent = {part: event.get(part) or 0.0 for part in PARTS}
    at, out = began + event["elapsed_s"] - sum(spent.values()), []
    for row, (part, title) in enumerate(PARTS.items(), start=1):
        if spent[part]:
            args = {k: event[k] for k in ("step", "loss", "tokens") if event.get(k) is not None}
            where = {"pid": pid, "tid": row, "ts": round(at * 1e6), "dur": round(spent[part] * 1e6)}
            out.append({"ph": "X", "name": title, **where, "args": args})
        at += spent[part]
    return out
