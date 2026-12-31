"""Own training code: `postlab start` brings it to PostLab, and nothing else does."""

import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import tinker

import postlab
from postlab import _connect

from .conftest import BASE, TOKEN

ROOT = Path(__file__).parents[3]

SCRIPT = f"""
import sys
import tinker
client = tinker.ServiceClient().create_lora_training_client("{BASE}", rank=4)
datum = tinker.Datum(
    model_input=tinker.ModelInput.from_ints([1, 2, 3]),
    loss_fn_inputs={{
        "target_tokens": tinker.TensorData(data=[2, 3, 4], dtype="int64", shape=[3]),
        "weights": tinker.TensorData(data=[1.0, 1.0, 1.0], dtype="float32", shape=[3]),
    }},
)
learned = client.forward_backward([datum], "cross_entropy")
client.optim_step(tinker.AdamParams(learning_rate=1e-3)).result()
print("loss", learned.result().metrics["loss:sum"], sys.argv[1:])
sys.exit(3)
"""


@pytest.fixture
def written(gateway, tmp_path, monkeypatch):
    """What the app writes down for scripts, and nothing in the environment."""
    monkeypatch.setenv("CFFIXED_USER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv(_connect.URL, raising=False)
    monkeypatch.delenv(_connect.KEY, raising=False)
    _connect.folder().mkdir(parents=True)
    file = _connect.folder() / "scripts.json"
    file.write_text(json.dumps({"url": gateway.url, "key": TOKEN}))
    return file


def test_a_script_needs_no_settings(gateway, written, tmp_path):
    script = tmp_path / "mine.py"
    script.write_text(SCRIPT)
    command = [sys.executable, "-m", "postlab.cli", "start", str(script), "--lr", "1"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert done.returncode == 3, done.stderr
    assert done.stdout.startswith("loss ") and "['--lr', '1']" in done.stdout
    assert [e["step"] for e in gateway.progress("step")] == [1]


def test_a_scripts_own_numbers_are_on_its_page(gateway, written, recwarn):
    url, key = _connect.find()
    client = (
        tinker.ServiceClient(base_url=url, api_key=key)
        .create_lora_training_client(BASE, rank=4)
        .result()
    )
    datum = tinker.Datum(
        model_input=tinker.ModelInput.from_ints([1, 2, 3]),
        loss_fn_inputs={"target_tokens": [2, 3, 4], "weights": [1.0, 1.0, 1.0]},
    )
    client.forward_backward([datum], "cross_entropy").result()
    client.optim_step(tinker.AdamParams(learning_rate=1e-3)).result()
    postlab.log({"reward/total": np.float32(0.5)}, length=12, nothing=float("nan"))
    (event,) = gateway.progress("numbers")
    assert (event["step"], event["numbers"]) == (1, {"reward/total": 0.5, "length": 12.0})
    assert not [w for w in recwarn if "postlab.log" in str(w.message)]


def test_a_number_that_cant_be_shown_stops_nothing(gateway, written, monkeypatch):
    with pytest.warns(UserWarning, match="No run of this script"):
        postlab.log(reward=1)
    written.unlink()
    with pytest.warns(UserWarning, match="isn't set up"):
        postlab.log(reward=1)


GUIDE = (ROOT / "docs/training-from-code.md").read_text()


@pytest.mark.parametrize("name", ["chat.py", "maths.py", "the guide's"])
def test_without_postlab_start_nothing_is_sent(name, tmp_path, monkeypatch):
    """Somebody with an account at the SDK's own service mustn't send it their examples."""
    script = tmp_path / "script.py"
    blocks = re.findall(r"```python\n(.*?)```", GUIDE, re.S)
    (guides,) = [code for code in blocks if "optim_step" in code]
    script.write_text(guides if name[-3:] != ".py" else (ROOT / "examples" / name).read_text())
    rows = {"prompt": "a", "completion": "b", "question": "1 + 1?", "answer": "2"}
    (tmp_path / "my-chats.jsonl").write_text(json.dumps(rows) + "\n")
    monkeypatch.delenv(_connect.URL, raising=False)
    monkeypatch.setenv(_connect.KEY, "tml-of-the-other-service")
    # Any call out would end differently: there's no network behind this proxy.
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    command = [sys.executable, str(script), "my-chats.jsonl"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=90, cwd=tmp_path)
    assert done.returncode == 1 and done.stderr.endswith("KeyError: 'TINKER_BASE_URL'\n")


def test_a_key_only_goes_where_it_belongs(written, monkeypatch):
    here = tuple(json.loads(written.read_text())[k] for k in ("url", "key"))
    monkeypatch.setenv(_connect.KEY, "tml-of-somebody-else")  # without an address: not for us
    assert _connect.find() == here
    monkeypatch.setenv(_connect.URL, "http://127.0.0.1:1")
    assert _connect.find() == ("http://127.0.0.1:1", "tml-of-somebody-else")
    monkeypatch.delenv(_connect.KEY)
    with pytest.raises(_connect.PostLabError, match="isn't"):
        _connect.find()  # not the app's key to another address


def test_before_the_app_was_opened(written):
    written.unlink()
    with pytest.raises(_connect.PostLabError, match="postlab open"):
        _connect.find()


def test_the_app_and_the_engine_do_not_need_the_sdk():
    code = (
        "import sys; sys.modules['tinker'] = None\n"
        "import postlab, postlab.gateway.api, postlab.engine.app, postlab.app.tryit\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
