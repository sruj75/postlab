"""The job's pass/fail (SPEC-recipes: Success criteria) on the real model, as the Self-test runs it.

Engine and recipe are separate processes, like in the app: on localhost (the Self-test), and over
iroh, with the engine found by its ID alone and ``postlab.link`` in between. Prints the runtime
and the per-step times so they can be recorded in SPEC-recipes.
"""

import base64
import json
import os
import secrets
import subprocess
import sys
import threading
import time

import pytest

from postlab.progress import parse_line
from postlab.recipes import pirate

pytestmark = pytest.mark.slow
STEPS = int(os.environ.get("POSTLAB_E2E_STEPS", "50"))


def python(*args, **kw):
    return subprocess.Popen(
        [sys.executable, "-I", "-m", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **kw,
    )


def secret(path):
    path.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="))
    path.chmod(0o600)
    return str(path)


def wait_for(proc, name, **fields):
    for line in proc.stdout:
        event = json.loads(line)
        if event["event"] == name and fields.items() <= event.items():
            return event
    raise AssertionError(f"no {name}: {proc.stderr.read()[-2000:]}")


def drain(proc):
    threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()


@pytest.mark.parametrize("over", ["localhost", "iroh"])
def test_fifty_pirate_steps(tmp_path, over):
    key = tmp_path / "key"
    secret(key)
    extra = ["--identity-file", secret(tmp_path / "identity")] if over == "iroh" else []
    engine = python("postlab.engine", "--key-file", str(key), "--port", "0", *extra)
    link = None
    try:
        port = wait_for(engine, "engine_ready")["port"]
        if over == "iroh":
            host_id = wait_for(engine, "network", online=True)["endpoint_id"]
            link = python("postlab.link", stdin=subprocess.PIPE)
            link.stdin.write(json.dumps({"cmd": "open", "id": host_id}) + "\n")
            link.stdin.flush()
            port = wait_for(link, "link_open")["port"]
            drain(link)
        drain(engine)
        began = time.monotonic()
        recipe = python(
            "postlab.recipes.sl_basic",
            "--host", f"http://127.0.0.1:{port}",
            "--key-file", str(key),
            "--data", str(pirate.TRAIN_PATH),
            "--steps", str(STEPS),
            "--out", str(tmp_path / "job"),
            "--close-at-end",
        )  # fmt: skip
        events = []
        for line in recipe.stdout:
            event = parse_line(line)
            events.append(event)
            if event.event == "step":
                print(f"step {event.step} loss {event.loss:.3f} t={event.elapsed_s}s", flush=True)
        code = recipe.wait(60)
        runtime = time.monotonic() - began
    finally:
        for proc in filter(None, (link, engine)):
            proc.terminate()
            proc.wait(10)
    assert code == 0, (events[-1:], recipe.stderr.read()[-2000:])

    done = events[-1]
    compares = [e for e in events if e.event == "compare"]
    base_pirate = sum(pirate.is_pirate(c.base) for c in compares)
    tuned_pirate = sum(pirate.is_pirate(c.finetuned) for c in compares)
    print(f"\nRUNTIME {runtime:.0f}s for {STEPS} steps")
    print(f"LOSS {done.first_loss:.3f} -> {done.final_loss:.3f}")
    print(f"PIRATE base {base_pirate}/5, fine-tuned {tuned_pirate}/5")
    for c in compares:
        print(f"  Q: {c.prompt}\n    base: {c.base[:90]!r}\n    tuned: {c.finetuned[:90]!r}")

    # SPEC-recipes success criteria 1-3
    assert done.final_loss < done.first_loss * 0.6
    adapter = tmp_path / "job" / "adapter"
    assert sorted(p.name for p in adapter.iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
    ]
    assert len(compares) == 5
    assert tuned_pirate >= 4 and base_pirate <= 1
