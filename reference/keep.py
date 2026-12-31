"""Keeps what a_run.py and plain.py found: every step's numbers, how far apart they are, and what it
was made with. No text of the data set.

    python reference/keep.py OUT NAME    # writes reference/results/NAME.json
"""

import json
import platform
import subprocess
import sys
from datetime import date
from importlib.metadata import version
from pathlib import Path

out, name = Path(sys.argv[1]), sys.argv[2]
here = Path(__file__).parent


def say(*command):
    return subprocess.run(command, capture_output=True, text=True, cwd=here).stdout.strip()


def lines(file):
    return [json.loads(line) for line in file.read_text().splitlines()]


(other,) = out.glob("plain-*.jsonl")
ours, plain = lines(out / "steps.jsonl"), lines(other)
steps = [
    {
        **{"step": a["step"], "postlab": a["loss"], "plain": b["loss"]},
        "seconds": [a["seconds"], b["seconds"]],
    }
    for a, b in zip(ours, plain, strict=True)
]
apart = [abs(s["postlab"] - s["plain"]) for s in steps]
changed = say("git", "status", "--porcelain", "--", "../python/src")
kept = {
    "date": str(date.today()),
    "commit": say("git", "rev-parse", "--short", "HEAD") + (" and changes" if changed else ""),
    "mac": f"{say('sysctl', '-n', 'machdep.cpu.brand_string')}, "
    f"{int(say('sysctl', '-n', 'hw.memsize')) >> 30} GB, macOS {platform.mac_ver()[0]}",
    "with": {name: version(name) for name in ("torch", "transformers", "peft")},
    "plain_model": other.stem.removeprefix("plain-"),
    **json.loads((out / "about.json").read_text()),
    "loss_apart": {"mean": sum(apart) / len(apart), "most": max(apart)},
    "steps": steps,
}
(here / "results").mkdir(exist_ok=True)
(here / "results" / f"{name}.json").write_text(json.dumps(kept, indent=1) + "\n")
print(json.dumps({k: kept[k] for k in ("mac", "loss_apart", "answers", "state")}))
