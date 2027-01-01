"""``postlab.log``: a script's own numbers on its run's page (SPEC-runs)."""

from __future__ import annotations

import os
import warnings
from collections.abc import Mapping
from math import isfinite

import httpx

from postlab import _connect


def log(numbers: Mapping[str, float] | None = None, /, **more: float) -> None:
    """Shows numbers that only your script knows on its page in PostLab, such as a reward:

        postlab.log(reward=sum(rewards) / len(rewards))

    They belong to the step before. If they can't be shown, there's a warning, and the script goes
    on.
    """
    numbers = {str(name): float(value) for name, value in {**(numbers or {}), **more}.items()}
    try:
        url, key = _connect.find()
        r = httpx.post(
            f"{url.rstrip('/')}/api/v1/postlab/report",
            headers={"X-API-Key": key},
            json={"pid": os.getpid(), "numbers": {k: v for k, v in numbers.items() if isfinite(v)}},
            timeout=10,
        )
        why = r.json()["error"] if r.is_error else None
    except (_connect.PostLabError, httpx.HTTPError, ValueError) as e:
        why = str(e) or type(e).__name__
    if why is not None:
        warnings.warn(f"postlab.log: {why}", stacklevel=2)
