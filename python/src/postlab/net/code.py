"""Pairing codes: ``postlab://pair?n=<endpoint id>&k=<key>``. Doesn't need iroh."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_PREFIX = "postlab://pair"
_ID = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"[A-Za-z0-9_-]{16,}")

_MESSAGES = {
    "empty": "The pairing code is empty. Copy it from Share this Mac on the host.",
    "not_a_pairing_code": "That isn't a PostLab pairing code. It starts with postlab://pair.",
    "older_postlab": "This code is from an older PostLab. Update PostLab on the other Mac, "
    "then copy a new code.",
    "missing_id": "The code doesn't say which host it's for. Copy it again.",
    "bad_id": "The host's ID in the code isn't valid: it may have been cut off. Copy it again.",
    "missing_key": "The code has no key. Copy it again.",
    "bad_key": "The key in the code isn't valid: it may have been cut off. Copy it again.",
}


class PairingError(ValueError):
    """Not a usable pairing code. ``problem`` is stable; the text never contains the key."""

    def __init__(self, problem: str):
        super().__init__(_MESSAGES[problem])
        self.problem = problem


@dataclass(frozen=True)
class PairingCode:
    endpoint_id: str
    key: str = field(repr=False)

    @property
    def text(self) -> str:
        return f"{_PREFIX}?n={self.endpoint_id}&k={self.key}"

    @classmethod
    def parse(cls, text: str) -> PairingCode:
        text = text.strip()
        if not text:
            raise PairingError("empty")
        if not is_pairing_code(text) or re.search(r"[#\s]", text):
            raise PairingError("not_a_pairing_code")
        query = text[len(_PREFIX) :].removeprefix("?")
        items = [item.partition("=")[::2] for item in query.split("&") if item]
        names = [name for name, _ in items]
        if len(set(names)) != len(names) or not set(names) <= {"n", "k", "h"}:
            raise PairingError("not_a_pairing_code")
        values = dict(items)
        if "h" in values:
            raise PairingError("older_postlab")
        endpoint_id, key = values.get("n", ""), values.get("k", "")
        for value, pattern, missing, bad in (
            (endpoint_id, _ID, "missing_id", "bad_id"),
            (key, _KEY, "missing_key", "bad_key"),
        ):
            if not value:
                raise PairingError(missing)
            if not pattern.fullmatch(value):
                raise PairingError(bad)
        return cls(endpoint_id, key)


def is_pairing_code(text: str) -> bool:
    """Meant as a pairing code, valid or not (``postlab://<session>/…`` is a checkpoint)."""
    rest = text.strip().removeprefix(_PREFIX)
    return rest != text.strip() and rest[:1] in ("", "?")
