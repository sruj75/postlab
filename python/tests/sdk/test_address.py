"""Where ``ServiceClient`` connects to."""

import subprocess
import sys

from postlab import _client


def test_repr_never_shows_the_key():
    assert "k" * 32 not in repr(_client.ServiceClient("http://127.0.0.1:1", "k" * 32))


def test_iroh_isnt_loaded():
    code = (
        "import sys; from postlab import _client; "
        "_client.ServiceClient('http://127.0.0.1:1', 'k' * 32);"
        "print('iroh' in sys.modules)"
    )
    out = subprocess.check_output([sys.executable, "-I", "-c", code], text=True)
    assert out.strip() == "False"
