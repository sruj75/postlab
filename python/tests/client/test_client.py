"""What the client needs and shows, without an engine."""

import subprocess
import sys

from postlab import _client


def test_repr_never_shows_the_key():
    assert "k" * 32 not in repr(_client.Engine("http://127.0.0.1:1", "k" * 32))


def test_it_needs_neither_iroh_nor_the_engine():
    code = (
        "import sys; from postlab import _client; _client.Engine('http://127.0.0.1:1', 'k' * 32);"
        "print([m for m in ('iroh', 'torch', 'peft', 'postlab.engine') if m in sys.modules])"
    )
    out = subprocess.check_output([sys.executable, "-I", "-c", code], text=True)
    assert out.strip() == "[]"
