"""Where PostLab is on this Mac, and the key that scripts show it (SPEC-gateway: Connecting code).

The app writes both to a file that only this user can read, so nobody has to copy them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

URL, KEY = "TINKER_BASE_URL", "TINKER_API_KEY"  # what the SDK reads by itself


class PostLabError(ValueError):
    """What PostLab says before anything starts."""


def folder() -> Path:
    home = Path(os.environ.get("CFFIXED_USER_HOME") or Path.home())  # moved in check builds
    return home / "Library/Application Support/PostLab"


def find() -> tuple[str, str]:
    """The address and the key: both from the environment if it has an address, or else both from
    the app. Never one from each, so a key only goes where it belongs."""
    if url := os.environ.get(URL):
        if key := os.environ.get(KEY):
            return url, key
        raise PostLabError(f"{URL} is set, but {KEY} isn't.")
    try:
        found = json.loads((folder() / "scripts.json").read_text())
        return found["url"], found["key"]
    except (OSError, ValueError, KeyError, TypeError):
        raise PostLabError(
            "PostLab isn't set up on this Mac yet. Open the app once: postlab open"
        ) from None


def environment() -> dict[str, str]:
    """For another program that reads them by itself."""
    url, key = find()
    return {URL: url, KEY: key}
