"""``ServiceClient("postlab://pair?…")`` reaches a host with no app running."""

import subprocess
import sys

import pytest

from postlab import _client
from postlab.net import dial
from postlab.net.code import PairingCode, PairingError

from ..conftest import KEY, serve_engine
from ..net.conftest import Host


@pytest.fixture
def code(tmp_path, monkeypatch, dialer):
    """A pairing code for a real engine. IDs can't be looked up offline, so the shared dialer
    is one that has been told the address."""
    from postlab.net import endpoint

    with serve_engine(tmp_path / "s") as url:
        host = Host(int(url.rsplit(":", 1)[1]))
        endpoint.run(dialer.open(host.id, addresses=host.addresses)).result(5)
        real_open = dialer.open
        monkeypatch.setattr(
            dialer, "open", lambda host_id: real_open(host_id, addresses=host.addresses)
        )
        monkeypatch.setattr(dial, "shared", lambda: dialer)
        yield PairingCode(host.id, KEY)
        host.stop()


def test_a_pairing_code_is_all_it_takes(code):
    service = _client.ServiceClient(code.text)
    assert service.get_server_capabilities().chip.startswith("Apple")
    tc = service.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4)
    assert tc.save_weights_for_sampler("x").result().path


def test_the_code_can_come_from_the_environment(code, monkeypatch):
    monkeypatch.setenv("POSTLAB_BASE_URL", code.text)
    monkeypatch.setenv("POSTLAB_API_KEY", "a-stale-key-from-before")  # the code's own key wins
    assert _client.ServiceClient().get_server_capabilities().busy is False


def test_repr_never_shows_the_key(code):
    assert KEY not in repr(_client.ServiceClient(code.text))


def test_a_bad_code_fails_right_away():
    with pytest.raises(PairingError):
        _client.ServiceClient("postlab://pair?h=192.168.1.20:8790&k=abcdefghijklmnop")


def test_iroh_isnt_loaded_for_a_plain_address():
    code = (
        "import sys; from postlab import _client; "
        "_client.ServiceClient('http://127.0.0.1:1', 'k' * 32);"
        "print('iroh' in sys.modules)"
    )
    out = subprocess.check_output([sys.executable, "-I", "-c", code], text=True)
    assert out.strip() == "False"
