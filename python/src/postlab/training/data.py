"""Datasets. From modal-dojo 0.1.3 (see NOTICE), with exactly its rows.

Rows are made on your own Mac. Friends' Macs only ever get tokens.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Literal

from postlab.recipes.sl_basic import DatasetError, load_examples
from postlab.training.errors import ConfigError

DatasetRow = dict[str, Any]
ROLES = ("system", "user", "assistant")
FEW = 20  # with fewer examples, all are trained on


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
            raise ConfigError(f"{path!r} is empty")
        there = set(json.loads(first))
        if missing := {k for k in (self.input_key(), self.label_key()) if k} - there:
            raise ConfigError(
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
            raise ConfigError(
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


class JsonlFile(DatasetConfig):
    """A file on this Mac with one example on each line, as the app's form takes it."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        if not self.path.is_file():
            raise ConfigError(f"There's no file {path}.")

    def input_key(self) -> str:
        return "messages"

    def label_key(self) -> None:
        return None

    def rows(self) -> Iterable[DatasetRow]:
        for where, line in self.lines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                raise ConfigError(f"{where} isn't JSON.") from None
            if not isinstance(row, dict):
                raise ConfigError(f"{where} isn't an example: it needs names, as in {{...}}.")
            yield row

    def lines(self) -> Iterator[tuple[str, str]]:
        with self.path.open() as f:
            for number, line in enumerate(f, start=1):
                if line.strip():
                    yield f"Line {number} of {self.path.name}", line


def as_dataset(given: Any) -> Any:
    return JsonlFile(given) if isinstance(given, str | Path) else given


def hold_back(rows: list[Any], count: int | None) -> tuple[list[Any], list[Any]]:
    """What's trained on, and what isn't. The same ones each time, whatever a run's seed."""
    if count is None:
        count = min(len(rows) // 10, 100) if len(rows) >= FEW else 0
    if count >= len(rows):
        raise ConfigError(f"hold_back={count} leaves nothing of {len(rows)} examples.")
    held = set(random.Random(0).sample(range(len(rows)), count))
    return [r for i, r in enumerate(rows) if i not in held], [rows[i] for i in sorted(held)]


class OnlineRollout(DatasetConfig):
    """No data: only how many questions your generate function makes up itself."""

    def __init__(self, n_rows: int) -> None:
        if n_rows < 1:
            raise ConfigError(f"OnlineRollout n_rows must be a positive integer; got {n_rows!r}")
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


def _named(dataset: DatasetConfig) -> Iterator[tuple[str, DatasetRow]]:
    """Each row, and what to call it if something is wrong with it."""
    if isinstance(dataset, JsonlFile):
        names = (where for where, _ in dataset.lines())
        yield from zip(names, dataset.rows(), strict=True)
    else:
        yield from ((f"Row {n}", dict(row)) for n, row in enumerate(dataset.rows(), start=1))


def _messages(where: str, given: Any, role: str) -> list[dict[str, str]]:
    """Text is one message of ``role``."""
    if isinstance(given, str) and given:
        return [{"role": role, "content": given}]
    if not isinstance(given, list) or not given:
        raise ConfigError(f"{where} needs text or a list of messages for {role!r}.")
    for m in given:
        if not isinstance(m, dict) or m.get("role") not in ROLES:
            raise ConfigError(f"{where}: each message needs a role, one of {', '.join(ROLES)}.")
        if not isinstance(m.get("content"), str):
            raise ConfigError(f"{where}: each message needs text as its content.")
    return [{"role": m["role"], "content": m["content"]} for m in given]


def pairs(dataset: DatasetConfig) -> Iterator[dict[str, list[dict[str, str]]]]:
    """Each row as two chats, one with the better answer and one with the worse.

    ``better`` and ``worse``, or ``chosen`` and ``rejected``: text or messages, that go after
    ``prompt`` or are whole chats already.
    """
    for where, row in _named(dataset):
        sides = {}
        for side, other in (("better", "chosen"), ("worse", "rejected")):
            given = row.get(side, row.get(other))
            if given is None:
                raise ConfigError(f'{where} has no "{side}" answer.')
            chat = _messages(where, given, "assistant")
            if chat[0]["role"] == "assistant":
                if row.get("prompt") is None:
                    raise ConfigError(f'{where} has no "prompt".')
                chat = _messages(where, row["prompt"], "user") + chat
            if chat[-1]["role"] != "assistant":  # one that says nothing can be the worse one
                raise ConfigError(f'{where}: "{side}" must end with an answer.')
            sides[side] = chat
        yield sides


def questions(dataset: DatasetConfig) -> Iterator[list[dict[str, str]]]:
    """Each row as a chat that ends with what the user asks."""
    for where, row in _named(dataset):
        given = next((row[k] for k in ("messages", "prompt", "question") if row.get(k)), None)
        if given is None:
            raise ConfigError(f'{where} has no "prompt".')
        chat = _messages(where, given, "user")
        if chat[-1]["role"] != "user":
            raise ConfigError(f"{where} must end with a question: the teacher answers it.")
        yield chat


def scored(dataset: DatasetConfig) -> Iterator[dict[str, Any]]:
    """Each row as a question, with its known answer if there's one, and what else is in the row.

    The question is ``question``, ``prompt`` or ``messages``, and the answer ``answer``, ``label``
    or ``completion``, or the last message if that's the assistant's.
    """
    mine = [k for k in (dataset.input_key(), dataset.label_key()) if k]
    for where, row in _named(dataset):
        row = dict(row)
        asked = [*mine[:1], "messages", "prompt", "question"]
        given = next((row.pop(k) for k in asked if row.get(k)), None)
        if given is None:
            raise ConfigError(f'{where} has no "question".')
        chat = _messages(where, given, "user")
        known = [*mine[1:], "answer", "label", "completion"]
        answer = next((row.pop(k) for k in known if row.get(k) not in (None, "")), None)
        if chat[-1]["role"] == "assistant" and len(chat) > 1:
            answer = answer or chat[-1]["content"]
            chat = chat[:-1]
        if chat[-1]["role"] != "user":
            raise ConfigError(f"{where} must end with a question: your model answers it.")
        yield {"messages": chat, "answer": None if answer is None else str(answer), "more": row}


def answered(dataset: DatasetConfig) -> Iterator[dict[str, Any]]:
    """The same, and each has to have its known answer."""
    for (where, _), row in zip(_named(dataset), scored(dataset), strict=True):
        if not row["answer"]:
            raise ConfigError(f'{where} has no "answer".')
        yield row


def chats(dataset: DatasetConfig) -> Iterator[list[dict[str, Any]]]:
    """Each row as a chat that ends with the answer to learn."""
    if isinstance(dataset, JsonlFile):
        try:
            yield from load_examples(dataset.path)
        except DatasetError as e:
            raise ConfigError(f"{dataset.path.name}, {e}") from None
        return
    if isinstance(dataset, HuggingFaceDataset) and dataset.input_format == "raw":
        raise ConfigError("input_format='raw' is not supported with loss_type='sft_loss'")
    input_key, label_key = dataset.input_key(), dataset.label_key()
    for row in dataset.rows():
        messages = row.get(input_key)
        if messages is None:
            raise ConfigError(f"SFT row is missing a prompt in column {input_key!r}")
        if not isinstance(messages, list):
            messages = [{"role": "user", "content": str(messages)}]
        if not messages or messages[-1].get("role") != "assistant":
            label = row.get(label_key) if label_key else None
            if label in (None, ""):
                raise ConfigError("SFT row has no label and does not end with an assistant turn")
            messages = [*messages, {"role": "assistant", "content": str(label)}]
        yield messages
