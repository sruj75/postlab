"""PostLab's engine and gateway on this one Mac, without the app, and then a command that uses them:

    cd python && .venv/bin/python ../scripts/one-mac.py ../examples/chat.py my-chats.jsonl

Your own Mac never trains for itself in PostLab. For trying out a script it doesn't matter whose Mac
it is.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from postlab.engine.app import create_app as engine
from postlab.engine.guards import Guards, default_max_model_gb
from postlab.gateway.api import create_app as gateway
from postlab.network import Macs, Network
from postlab.runs.runs import Runs

ENGINE, GATEWAY = 8795, 8796
KEY, TOKEN = "k" * 30, "tml-postlab-check-0123456789"


def serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)


def this_mac(room_gb):
    """As the app says it of somebody else's."""
    yes, no = ("available",), ("busy", "on_battery", "only_on_power", "battery_low", "yours")
    says = {**dict.fromkeys(yes, True), **dict.fromkeys(no, False), "version": "x", "stays": 1.0}
    says |= {"max_model_gb": room_gb, "room_gb": room_gb}
    url = f"http://127.0.0.1:{ENGINE}"
    return {"id": "mac-1", "name": "this Mac", "url": url, "key": KEY, "says": says}


def main():
    with tempfile.TemporaryDirectory() as folder:
        jobs = Path(folder) / "jobs"
        jobs.mkdir()

        room_gb = default_max_model_gb()
        network = Network(jobs.with_name("speeds.json"))
        network.hear(
            Macs.model_validate({"version": "x", "new": False, "macs": [this_mac(room_gb)]})
        )
        guards = Guards(max_model_gb=room_gb)
        serve(engine(KEY, sessions_dir=Path(folder) / "sessions", guards=guards), ENGINE)
        serve(gateway(lambda: TOKEN, Runs(network, jobs)), GATEWAY)
        env = {
            **os.environ,
            "TINKER_BASE_URL": f"http://127.0.0.1:{GATEWAY}",
            "TINKER_API_KEY": TOKEN,
            "CFFIXED_USER_HOME": folder,
            "HF_HUB_DISABLE_PROGRESS_BARS": "1",
        }
        env["HF_HOME"] = env.get("HF_HOME") or str(Path.home() / ".cache/huggingface")
        python = os.environ.get("SCRIPT_PYTHON") or sys.executable  # with its own libraries
        code = subprocess.run([python, *sys.argv[1:]], env=env).returncode
        until = time.monotonic() + 60  # a run's result comes here after the run is over
        while not all(over(file) for file in jobs.glob("*/progress.jsonl")):
            if time.monotonic() > until:
                break
            time.sleep(0.2)
        return code


def over(log):
    last = log.read_text().splitlines()[-1:]
    return bool(last) and json.loads(last[0])["event"] in ("done", "cancelled", "error")


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)  # the two servers never end by themselves
