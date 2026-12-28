"""Models. Reading a Qwen answer is from modal-dojo 0.1.3 (see NOTICE).

The names are Hugging Face's own. A friend's Mac trains the same model in 4 bits
(``postlab.models``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from postlab import models
from postlab.training.errors import ConfigError


class ModelArchitecture:
    """Sizes that Dojo's engine asks for. Taken, and not needed: ours reads the model's files."""

    def __init__(self, **sizes: Any) -> None:
        self.__dict__.update(sizes)


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedResponse:
    """An answer without the thinking and the tool calls, and those by themselves."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    thinking: str | None = None


class ModelConfig:
    model_name: str = ""
    revision: str | None = None  # of the tokenizer; Macs train one fixed 4-bit file
    model_path: str | None = None
    architecture: ModelArchitecture | None = None
    response_parser: Callable[[str], ParsedResponse] | None = None
    requires_bshd: bool = False
    audio_placeholder: str = ""

    def __init__(self, **kwargs: Any) -> None:
        for name, value in kwargs.items():
            setattr(self, name, value)

    def download(self) -> None:
        raise NotImplementedError(f"{type(self).__name__} has no download()")

    def parse_response(self, text: str) -> ParsedResponse:
        if self.response_parser is not None:
            return self.response_parser(text)
        return ParsedResponse(content=text)


class HFModelConfiguration(ModelConfig):
    def download(self) -> None:
        """All of it, to this Mac. Training doesn't need that: the Mac that trains has its own."""
        from huggingface_hub import snapshot_download

        snapshot_download(repo_id=self.model_name, revision=self.revision)


_TOOL_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def _tool_call(block: str) -> ToolCall | None:
    try:
        data = json.loads(block)
        return ToolCall(name=data.get("name", ""), arguments=data.get("arguments", {}))
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return None


def parse_qwen3_response(text: str) -> ParsedResponse:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.rsplit("<|im_start|>assistant", 1)[-1].replace("<|im_end|>", "")
    thinking = None
    if "</think>" in text:
        head, text = text.split("</think>", 1)
        thinking = head.replace("<think>", "").strip() or None
    text = text.replace("<think>", "")
    calls = [call for m in _TOOL_CALL.finditer(text) if (call := _tool_call(m.group(1)))]
    content = _TOOL_CALL.sub("", text).strip()
    return ParsedResponse(content=content, tool_calls=calls, thinking=thinking)


class Qwen3_0_6B(HFModelConfiguration):
    model_name = "Qwen/Qwen3-0.6B"
    revision = "c1899de289a04d12100db370d81485cdf75e47ca"
    response_parser = staticmethod(parse_qwen3_response)


class Qwen3_1_7B(HFModelConfiguration):
    model_name = "Qwen/Qwen3-1.7B"
    revision = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"
    response_parser = staticmethod(parse_qwen3_response)


class Qwen3_4B(HFModelConfiguration):
    model_name = "Qwen/Qwen3-4B"
    revision = "1cfa9a7208912126459214e8b04321603b3df60c"
    response_parser = staticmethod(parse_qwen3_response)


class Qwen3_8B(HFModelConfiguration):
    model_name = "Qwen/Qwen3-8B"
    revision = "b968826d9c46dd6066d109eabc6255188de91218"
    response_parser = staticmethod(parse_qwen3_response)


# Dojo has none of these.


class Qwen3_4B_Instruct_2507(HFModelConfiguration):
    model_name = "Qwen/Qwen3-4B-Instruct-2507"
    response_parser = staticmethod(parse_qwen3_response)


class Llama3_2_1B_Instruct(HFModelConfiguration):
    model_name = "meta-llama/Llama-3.2-1B-Instruct"


class Llama3_2_3B_Instruct(HFModelConfiguration):
    model_name = "meta-llama/Llama-3.2-3B-Instruct"


class Llama3_1_8B_Instruct(HFModelConfiguration):
    model_name = "meta-llama/Llama-3.1-8B-Instruct"


def known_model(name: str) -> None:
    """Raises if PostLab doesn't have it."""
    try:
        models.file_for(name)
    except ValueError as e:
        raise ConfigError(str(e)) from None


def by_name(name: str) -> ModelConfig:
    """What's known about a model, or only its name."""
    for known in HFModelConfiguration.__subclasses__():
        if known.model_name == name and known.__module__ == __name__:
            return known()
    return HFModelConfiguration(model_name=name)
