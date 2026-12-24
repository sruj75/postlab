"""Key files: written by the app with mode 0600, read by the engine and the recipes."""

import base64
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


def read_identity(path: Path) -> bytes:
    """A host's iroh secret key: 32 random bytes as URL-safe base64, like the pairing key."""
    try:
        raw = base64.b64decode(read_key(path) + "=", altchars=b"-_", validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise SystemExit(f"identity in {path} isn't 32 bytes of URL-safe base64")
    return raw
