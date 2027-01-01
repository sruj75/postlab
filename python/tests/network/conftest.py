"""Macs as the app lists them."""

import json
from pathlib import Path

from postlab.network.pick import Listed, Says

# What a Mac says, as the app reads it.
IDLE = Path(__file__).parents[3] / "desktop/crates/core/tests/fixtures/info_idle.json"


def mac(letter, online=True, **says):
    says = Says(**({"stays": 0.8} | json.loads(IDLE.read_text()) | says)) if online else None
    return Listed(id=letter, name=f"Mac {letter}", url="http://a", key="k", says=says)
