"""What a run and an endpoint both do with the SDK."""

from __future__ import annotations

from typing import Any

import tinker

from postlab import _client, models


def tokenizer_for(model: str, revision: str | None = None) -> Any:
    if model.startswith("meta-llama/"):  # Meta's own needs an account
        return _client.load_tokenizer(models.file_for(model))
    return _client.load_tokenizer(model, revision)


def in_words(e: tinker.TinkerError) -> str:
    """What PostLab said, without what the SDK puts around it."""
    if isinstance(e, tinker.APIStatusError) and isinstance(e.body, dict) and "error" in e.body:
        return ours(str(e.body["error"]))
    if isinstance(e, tinker.APIConnectionError):
        return "PostLab isn't answering. Is it open?"
    return ours(str(e).removeprefix("Request failed: ").partition(" for self.request_id=")[0])


def ours(text: str) -> str:
    """A saved state's path, as PostLab writes it. The gateway takes both."""
    return text.replace("tinker://", "postlab://")
