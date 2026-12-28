"""Datasets, with Modal Dojo's interface and exactly its rows. From modal-dojo 0.1.3 (see NOTICE).

Rows are made on your own Mac. Friends' Macs only ever get tokens.
"""

from __future__ import annotations

import hashlib
import json
import os
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from typing import Any, Literal

from postlab.dojo.errors import DojoConfigError

DatasetRow = dict[str, Any]


def _fingerprint(fields: dict[str, Any]) -> str:
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


class DatasetConfig(ABC):
    """Subclass it for your own data: ``rows()``, and the names of two columns."""

    def cache_key(self) -> str | None:
        return None

    @abstractmethod
    def input_key(self) -> str:
        """The column with the prompt."""

    @abstractmethod
    def label_key(self) -> str | None:
        """The column with the right answer, or None."""

    def output_format(self) -> str:
        return "jsonl"

    def apply_chat_template(self) -> bool:
        return True

    @abstractmethod
    def rows(self) -> Iterable[DatasetRow]:
        """The raw examples."""

    def write(self, path: str) -> None:
        with open(path, "w") as f:
            for row in self.rows():
                f.write(json.dumps(row) + "\n")

    def validate_written(self, path: str) -> None:
        if not os.path.exists(path):
            raise FileNotFoundError(f"{type(self).__name__}.write() did not produce {path!r}.")
        with open(path) as f:
            first = f.readline().strip()
        if not first:
            raise DojoConfigError(f"{path!r} is empty")
        there = set(json.loads(first))
        if missing := {k for k in (self.input_key(), self.label_key()) if k} - there:
            raise DojoConfigError(
                f"{type(self).__name__} is missing the column(s) {sorted(missing)}. It has "
                f"{sorted(there)}. Rename them, or change input_key() and label_key()."
            )


class HuggingFaceDataset(DatasetConfig):
    """A dataset on Hugging Face.

    ``input_format`` says what's in ``input_column``: plain ``text``, which is put into
    ``prompt_template`` and made a chat, or ``messages``, or ``raw``, which no fine-tuning takes.
    """

    def __init__(
        self,
        hf_repo: str,
        *,
        hf_split: str = "train",
        hf_config: str | None = None,
        input_column: str,
        output_column: str | None = None,
        input_format: Literal["text", "messages", "raw"] = "text",
        system_prompt: str = "",
        prompt_template: str = "{input}",
        always_download: bool = False,
    ):
        if input_format not in ("text", "messages", "raw"):
            raise DojoConfigError(
                f"input_format must be one of text/messages/raw, got {input_format!r}"
            )
        self.hf_repo = hf_repo
        self.hf_split = hf_split
        self.hf_config = hf_config
        self.input_column = input_column
        self.output_column = output_column
        self.input_format = input_format
        self.system_prompt = system_prompt
        self.prompt_template = prompt_template
        self.always_download = always_download

    def cache_key(self) -> str | None:
        about = dict(vars(self))
        return None if about.pop("always_download") else _fingerprint(about)

    def input_key(self) -> str:
        return "messages" if self.input_format == "text" else self.input_column

    def label_key(self) -> str | None:
        if self.input_format == "text":
            return "label" if self.output_column else None
        return self.output_column

    def apply_chat_template(self) -> bool:
        return self.input_format != "raw"

    def _load(self) -> Any:
        from datasets import load_dataset

        ds = load_dataset(self.hf_repo, self.hf_config, split=self.hf_split)
        if self.input_format == "text":
            ds = ds.map(self._to_chat, remove_columns=ds.column_names)
        return ds

    def _to_chat(self, row: DatasetRow) -> DatasetRow:
        messages = []
        if self.system_prompt:
            messages.append({"role": "system", "content": self.system_prompt})
        content = self.prompt_template.format(input=row[self.input_column])
        messages.append({"role": "user", "content": content})
        result: DatasetRow = {"messages": messages}
        if self.output_column:
            result["label"] = str(row[self.output_column])
        return result

    def rows(self) -> Iterable[DatasetRow]:
        for row in self._load():
            yield dict(row)


class OnlineRollout(DatasetConfig):
    """No data: only how many questions your generate function makes up itself."""

    def __init__(self, n_rows: int) -> None:
        if n_rows < 1:
            raise DojoConfigError(
                f"OnlineRollout n_rows must be a positive integer; got {n_rows!r}"
            )
        self.n_rows = n_rows

    def cache_key(self) -> str | None:
        return f"online-rollout-{self.n_rows}-conversation"

    def input_key(self) -> str:
        return "prompt"

    def label_key(self) -> str:
        return "label"

    def apply_chat_template(self) -> bool:
        return False

    def rows(self) -> Iterable[DatasetRow]:
        for i in range(self.n_rows):
            yield {"prompt": [{"role": "user", "content": ""}], "label": str(i)}


def chats(dataset: DatasetConfig) -> Iterator[list[dict[str, Any]]]:
    """For fine-tuning: each row as a chat that ends with the answer to learn."""
    if isinstance(dataset, HuggingFaceDataset) and dataset.input_format == "raw":
        raise DojoConfigError("input_format='raw' is not supported with loss_type='sft_loss'")
    input_key, label_key = dataset.input_key(), dataset.label_key()
    for row in dataset.rows():
        messages = row.get(input_key)
        if messages is None:
            raise DojoConfigError(f"SFT row is missing a prompt in column {input_key!r}")
        if not isinstance(messages, list):
            messages = [{"role": "user", "content": str(messages)}]
        if not messages or messages[-1].get("role") != "assistant":
            label = row.get(label_key) if label_key else None
            if label in (None, ""):
                raise DojoConfigError(
                    "SFT row has no label and does not end with an assistant turn"
                )
            messages = [*messages, {"role": "assistant", "content": str(label)}]
        yield messages
