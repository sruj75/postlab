"""The SDK's own command, against PostLab: what it says about runs and saved states is true, and
what it deletes is gone."""

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

from .conftest import BASE, TOKEN, until
from .test_saving import train


def test_the_sdks_own_command(gateway, tmp_path):
    def tinker(*args, fails=False):
        env = {**os.environ, "TINKER_BASE_URL": gateway.url, "TINKER_API_KEY": TOKEN}
        command = [Path(sys.executable).parent / "tinker", "--format", "json", *args]
        done = subprocess.run(command, env=env, capture_output=True, text=True, cwd=tmp_path)
        assert (done.returncode != 0) is fails, done.stderr
        return done.stderr + done.stdout if fails else done.stdout

    client = gateway.client()
    tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    train(tc, 2)
    kept = tc.save_state("kept").result().path
    asked = tc.save_weights_for_sampler("asked").result().path
    until(lambda: gateway.runs.saved[asked].here and gateway.runs.saved[kept].here)
    client.close("success").result()
    until(lambda: not gateway.runs.going)

    assert "Qwen/Qwen3-0.6B" in tinker("model", "list")
    run = tc.model_id
    assert run in tinker("run", "list") and BASE in tinker("run", "info", run)
    listed = tinker("checkpoint", "list", "--run-id", run)
    assert kept in listed and asked in listed
    assert kept in tinker("checkpoint", "info", kept)
    tinker("checkpoint", "set-ttl", kept, "--ttl", "7200")
    assert gateway.runs.saved[kept].expires is not None

    tinker("checkpoint", "download", asked, "--output", str(tmp_path / "out"))
    names = {f.name for f in (tmp_path / "out").rglob("*")}
    for archive in (tmp_path / "out").rglob("*.tar*"):
        with tarfile.open(archive) as packed:
            names |= {Path(name).name for name in packed.getnames()}
    assert {"adapter_model.safetensors", "adapter_config.json"} <= names

    tinker("checkpoint", "delete", asked, "--yes")
    assert asked not in tinker("checkpoint", "list", "--run-id", run)
    assert "PostLab" in tinker("checkpoint", "publish", kept, fails=True)
    assert json.loads(tinker("checkpoint", "list", "--run-id", run))
