"""The answers a script trains on, for its run's page: the question, what was written, and how
strongly it was rewarded or discouraged. Read from what the script sends anyway (SPEC-rl).

They're in the run's folder on this Mac, in ``answers.jsonl``, and go nowhere else.
"""

from __future__ import annotations

import json
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from postlab import _types as types
from postlab import models
from postlab.recipes.sl_basic import full_disk_is_fine

QUESTIONS, ANSWERS = 4, 8  # of each step, and to each question
LONGEST = 4000  # letters
STEPS = 200  # the newest that are kept, at least
ROLES = ("system", "user", "assistant", "tool")


class Words:
    """A model's tokens as people read them."""

    def __init__(self, tokenizer: Any):
        self.tokenizer = tokenizer
        added = tokenizer.get_added_tokens_decoder()
        self._special = {number for number, token in added.items() if token.special}

    def answer(self, tokens: list[int]) -> str:
        return self.tokenizer.decode(tokens, skip_special_tokens=True).strip()

    def question(self, tokens: list[int]) -> str:
        """What the user said last. Chat formats differ, but all have a role between special
        tokens, or before the first line's end. Without one it's all of the text."""
        role, parts = "", []
        for text in self._between(tokens):
            head, _, rest = text.lstrip().partition("\n")
            if head.strip() in ROLES:
                role, text = head.strip(), rest
            if text.strip():
                parts.append((role, text.strip()))
        asked = [text for role, text in parts if role == "user"]
        return asked[-1] if asked else "\n".join(text for _, text in parts)

    def _between(self, tokens: list[int]) -> list[str]:
        found: list[list[int]] = [[]]
        for token in tokens:
            if token in self._special:
                found.append([])
            else:
                found[-1].append(token)
        return [self.tokenizer.decode(part) for part in found if part]


@lru_cache(maxsize=2)
def words_of(base_model: str) -> Words:
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    return Words(
        Tokenizer.from_file(hf_hub_download(models.file_for(base_model), "tokenizer.json"))
    )


def short(text: str, end: bool = False) -> str:
    """``end``: the end is what matters."""
    if len(text) <= LONGEST:
        return text
    return "…" + text[1 - LONGEST :] if end else text[: LONGEST - 1] + "…"


def split(d: types.Datum) -> tuple[list[int], list[int], float]:
    """The question, the answer, and its strength: the average over the answer's tokens."""
    tokens, inputs = d.model_input.to_ints(), d.loss_fn_inputs
    advantages, likely = (list(inputs[k].data) for k in ("advantages", "logprobs"))
    # Before the first token that the model wrote, scripts send zeros.
    there = (i for i, both in enumerate(zip(advantages, likely, strict=True)) if any(both))
    at = next(there, len(tokens) - 1)
    answer = [*tokens[at + 1 :], int(inputs["target_tokens"].data[-1])]
    return tokens[: at + 1], answer, sum(advantages[at:]) / len(answer)


class Shown:
    """One run's file."""

    def __init__(self, folder: Path, base_model: str):
        self.file, self.base_model = folder / "answers.jsonl", base_model
        self._step, self._had = 0, {}  # of that step so far: how many answers to each question
        self._failed, self._lines = False, 0

    def add(self, step: int, data: list[types.Datum]) -> None:
        """Some of them. A step's batch may come in parts."""
        if self._failed:
            return
        if step != self._step:
            self._step, self._had = step, {}
        chosen: dict[tuple[int, ...], list[tuple[list[int], float]]] = {}
        left_out = 0
        for d in data:
            question, answer, strength = split(d)
            key = tuple(question)
            if (key not in self._had and len(self._had) == QUESTIONS) or (
                self._had.get(key, 0) == ANSWERS
            ):
                left_out += 1
                continue
            self._had[key] = self._had.get(key, 0) + 1
            chosen.setdefault(key, []).append((answer, strength))
        try:
            words = words_of(self.base_model)
            questions = [
                {
                    "question": short(words.question(list(question)), end=True),
                    "answers": [
                        {"text": short(words.answer(answer)), "strength": round(strength, 6)}
                        for answer, strength in answers
                    ],
                }
                for question, answers in chosen.items()
            ]
        except Exception as e:  # whatever that model's files are like: the training goes on
            self._failed = True
            why = (str(e) or type(e).__name__).splitlines()[0]
            print(f"the answers can't be shown: {why}", file=sys.stderr, flush=True)
            return
        with full_disk_is_fine():
            self._write({"step": step, "questions": questions, "left_out": left_out})

    def _write(self, one: dict[str, Any]) -> None:
        with self.file.open("a") as f:
            f.write(json.dumps(one) + "\n")
        self._lines = self._lines + 1 if self._lines else self._count()  # it may be carried on
        if self._lines > 2 * STEPS:
            kept = self.file.read_text().splitlines(keepends=True)[-STEPS:]
            new = self.file.with_suffix(".tmp")
            new.write_text("".join(kept))
            os.replace(new, self.file)
            self._lines = len(kept)

    def _count(self) -> int:
        with self.file.open() as f:
            return sum(1 for _ in f)
