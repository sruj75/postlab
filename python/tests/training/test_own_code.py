"""Own training code: it finds PostLab by itself, under our name or the SDK's."""

import json
import subprocess
import sys

import numpy as np
import pytest
import tinker

import postlab
from postlab import _connect

from ..gateway.conftest import BASE, TOKEN, gateway  # noqa: F401

SCRIPT = f"""
import sys
import {{sdk}} as sdk
client = sdk.ServiceClient().create_lora_training_client("{BASE}", rank=4)
datum = sdk.Datum(
    model_input=sdk.ModelInput.from_ints([1, 2, 3]),
    loss_fn_inputs={{{{
        "target_tokens": sdk.TensorData(data=[2, 3, 4], dtype="int64", shape=[3]),
        "weights": sdk.TensorData(data=[1.0, 1.0, 1.0], dtype="float32", shape=[3]),
    }}}},
)
learned = client.forward_backward([datum], "cross_entropy")
client.optim_step(sdk.AdamParams(learning_rate=1e-3)).result()
print("loss", learned.result().metrics["loss:sum"], sys.argv[1:])
sys.exit(3)
"""


@pytest.fixture
def written(gateway, tmp_path, monkeypatch):  # noqa: F811
    """What the app writes down for scripts, and nothing in the environment."""
    monkeypatch.setenv("CFFIXED_USER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv(_connect.URL, raising=False)
    monkeypatch.delenv(_connect.KEY, raising=False)
    _connect.folder().mkdir(parents=True)
    file = _connect.folder() / "scripts.json"
    file.write_text(json.dumps({"url": gateway.url, "key": TOKEN}))
    return file


@pytest.mark.parametrize("sdk", ["postlab", "tinker"])
def test_a_script_needs_no_settings(gateway, written, tmp_path, sdk):  # noqa: F811
    script = tmp_path / "mine.py"
    script.write_text(SCRIPT.format(sdk=sdk))
    command = [sys.executable, "-m", "postlab.training.cli", "start", str(script), "--lr", "1"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert done.returncode == 3, done.stderr
    assert done.stdout.startswith("loss ") and "['--lr', '1']" in done.stdout
    assert [e["step"] for e in gateway.progress("step")] == [1]


def test_a_scripts_own_numbers_are_on_its_page(gateway, written, recwarn):  # noqa: F811
    client = postlab.ServiceClient().create_lora_training_client(BASE, rank=4).result()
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


def test_a_number_that_cant_be_shown_stops_nothing(gateway, written, monkeypatch):  # noqa: F811
    with pytest.warns(UserWarning, match="No run of this script"):
        postlab.log(reward=1)
    written.unlink()
    with pytest.warns(UserWarning, match="isn't set up"):
        postlab.log(reward=1)


def test_our_names_are_the_sdks():
    assert issubclass(postlab.ServiceClient, tinker.ServiceClient)
    assert postlab.types is tinker.types and postlab.AdamParams is tinker.AdamParams
    assert postlab.TrainingClient is tinker.TrainingClient
    # Two of the SDK's are only in ``types`` here, because recipes have their own.
    ours = {n for n in tinker.__all__ if not n.startswith("__") and n in postlab._WHERE}
    assert ours == {"Checkpoint", "CheckpointType", "TrainingRun"}


def test_a_key_only_goes_where_it_belongs(written, monkeypatch):
    here = tuple(json.loads(written.read_text())[k] for k in ("url", "key"))
    monkeypatch.setenv(_connect.KEY, "tml-of-somebody-else")  # without an address: not for us
    assert _connect.find() == here
    monkeypatch.setenv(_connect.URL, "http://127.0.0.1:1")
    assert _connect.find() == ("http://127.0.0.1:1", "tml-of-somebody-else")
    monkeypatch.delenv(_connect.KEY)
    with pytest.raises(postlab.PostLabError, match="isn't"):
        _connect.find()  # not the app's key to another address


def test_before_the_app_was_opened(written):
    written.unlink()
    with pytest.raises(postlab.PostLabError, match="postlab open"):
        postlab.ServiceClient()


def test_the_app_and_the_engine_do_not_need_the_sdk():
    code = (
        "import sys; sys.modules['tinker'] = None\n"
        "import postlab, postlab.gateway.api, postlab.engine.app, postlab.recipes.sl_basic\n"
        "try: postlab.ServiceClient\n"
        "except ImportError as e: print(e)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert "isn't installed" in done.stdout, done.stderr
