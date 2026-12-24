"""Key files: written by the app with mode 0600, read by the engine and the recipes."""

import stat
from pathlib import Path


def read_key(path: Path) -> str:
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"key file {path} must be readable only by you (chmod 600)")
    key = path.read_text().strip()
    if len(key) < 16:
        raise SystemExit(f"key in {path} is too short")
    return key
