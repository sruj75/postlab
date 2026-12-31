"""A script may use another version of the library than PostLab does. ``scripts/tinker-versions.sh``
gets them, and says where they are in POSTLAB_TINKERS. Without it: the one we name."""

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from .conftest import BASE, TOKEN
from .test_training import ROWS

SCRIPT = Path(__file__).with_name("a_script.py")
OTHERS = [Path(p) for p in os.environ.get("POSTLAB_TINKERS", "").split(":") if p]


def run(gateway, folder: Path | None) -> tuple[str, dict]:
    env = {**os.environ, "TINKER_BASE_URL": gateway.url, "TINKER_API_KEY": TOKEN}
    if folder is not None:
        env["PYTHONPATH"] = str(folder)
    args = [sys.executable, "-W", "ignore", str(SCRIPT), BASE, json.dumps(ROWS)]
    done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("SAID ")]
    assert lines, (done.stdout + done.stderr)[-3000:]
    _, version, said = lines[0].split(" ", 2)
    return version, json.loads(said)


@pytest.mark.parametrize("version", ["0.37.0", "0.9.3", "0.38.0", "0.44.1", "1.0", "main", ""])
def test_one_that_is_too_old_is_told_at_once(gateway, version):
    r = httpx.post(
        f"{gateway.url}/api/v1/create_session",
        headers={"X-API-Key": TOKEN},
        json={"sdk_version": version, "tags": []},
    )
    if version in ("0.37.0", "0.9.3"):
        assert r.status_code == 400
        assert f"library is {version}, and PostLab needs 0.38 or later." in r.json()["error"]
    else:
        assert r.status_code == 200


@pytest.mark.parametrize("folder", [None, *OTHERS], ids=lambda f: f.name if f else "ours")
def test_a_script_gives_the_same_with_each_version(gateway, folder):
    version, said = run(gateway, folder)
    if folder is not None:
        assert version == folder.name
    assert said["models"] and said["losses"][0] > said["losses"][2]
    assert said["own"] < 2 * said["losses"][2]
    assert said["after"][0] == pytest.approx(said["after"][1], abs=1e-4)
    one, two = said["answers"]
    assert one == two and len(one) == 8 and len(said["scores"]) == 2
    assert "weights/four" in said["saved"]
    if folder is not None:
        _, ours = run(gateway, None)
        for what in ("losses", "scores", "after"):
            assert said[what] == pytest.approx(ours[what], abs=1e-4), what
        assert said["own"] == pytest.approx(ours["own"], abs=1e-3)
        assert said["answers"] == ours["answers"]
