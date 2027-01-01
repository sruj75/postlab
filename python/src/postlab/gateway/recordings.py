"""What was recorded while answers were written, for training with ``stable_reinforce``
(SPEC-gateway: RL).

It stays on this Mac, by ``sequence_id``. A script names the answer behind each part of an example,
and that is checked here: the wrong answer, or one that's no longer kept, is refused.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from postlab import _types as types
from postlab._refused import Refused
from postlab.gateway.proto import tinker_public_pb2 as pb

KEPT_S = 24 * 3600.0  # since it was last trained on
MOST_BYTES = 4 * 2**30  # then the oldest go first
KEEP_FREE = 5 * 2**30


@dataclass
class _Answers:
    """One call's, in one file."""

    file: Path
    bytes: int
    script: str
    used: float


class Recordings:
    def __init__(self, folder: Path):
        self.folder, self._kept = folder, OrderedDict[str, _Answers]()
        self._lock = threading.Lock()  # reading and writing are done beside the event loop
        shutil.rmtree(folder, ignore_errors=True)  # their scripts ended with the last PostLab

    def keep(
        self, script: str, request: str, prompt: list[int], answers: list[types.SampledSequence]
    ) -> None:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        file = self.folder / request.replace(":", "-")
        text = json.dumps(
            {
                "prompt": prompt,
                "answers": [
                    {"tokens": a.tokens, "recorded": a.recorded.model_dump(mode="json")}
                    for a in answers
                ],
            }
        )
        file.write_text(text)
        with self._lock:
            self._kept[request] = _Answers(file, len(text), script, time.monotonic())
            self._make_room()

    def _make_room(self) -> None:
        total, now = sum(k.bytes for k in self._kept.values()), time.monotonic()
        while self._kept:
            oldest = next(iter(self._kept))
            kept = self._kept[oldest]
            full = total > MOST_BYTES or shutil.disk_usage(self.folder).free < KEEP_FREE
            if now - kept.used < KEPT_S and not (full and len(self._kept) > 1):
                return
            total -= kept.bytes
            self._drop(oldest)

    def _drop(self, request: str) -> None:
        self._kept.pop(request).file.unlink(missing_ok=True)

    def forget(self, script: str) -> None:
        """It's over, and its answers can't be named by anybody else."""
        with self._lock:
            for request in [r for r, k in self._kept.items() if k.script == script]:
                self._drop(request)

    def attach(
        self,
        script: str,
        data: list[types.Datum],
        spans: list[tuple[list[pb.ProvenanceSpan], list[pb.ProvenanceSpan]]],
    ) -> list[types.Datum]:
        """Each example with what was recorded for its tokens."""
        with self._lock:
            return self._attach(script, data, spans)

    def _attach(self, script, data, spans) -> list[types.Datum]:
        read: dict[str, dict] = {}
        found = []
        for i, (d, (inputs, targets)) in enumerate(zip(data, spans, strict=True)):
            one = _Example(f"example {i + 1}", lambda name: self._find(script, name, read))
            one.check_input(d, inputs)
            found.append(d.model_copy(update={"recorded": one.recorded(d, targets)}))
        for request in read:
            self._kept[request].used = time.monotonic()
            self._kept.move_to_end(request)
        return found

    def _find(self, script: str, name: str, read: dict[str, dict]) -> tuple[dict, dict]:
        """The call and the answer behind a ``sequence_id``."""
        request, _, number = name.rpartition(":")
        kept = self._kept.get(request)
        if kept is None or kept.script != script or not number.isdecimal():
            raise Refused(
                f"nothing is recorded for the sequence_id {name!r}. It needs a sampling client of "
                "this script with record_stability_info=True, and is kept for a day after its "
                "last use."
            )
        if request not in read:
            read[request] = json.loads(kept.file.read_text())
        call = read[request]
        if int(number) >= len(call["answers"]):
            raise Refused(f"there's no answer {name!r}.")
        return call, call["answers"][int(number)]


class _Example:
    def __init__(self, where: str, find):
        self.where, self._find = where, find

    def _parts(self, field: str, spans: list[pb.ProvenanceSpan], length: int):
        """(where in the field, the answer, its tokens there, and whether they were written)."""
        if sum(_arm(s)[1].length for s in spans) != length:
            raise Refused(f"{self.where}: its {field} spans don't cover its {length} positions.")
        at = 0
        for span in spans:
            written, arm = _arm(span)
            if arm.length == 0:
                continue
            try:
                call, answer = self._find(arm.sequence_id)
            except Refused as e:
                raise Refused(f"{self.where}: {e}") from None
            whole = answer["tokens"] if written else call["prompt"]
            tokens = whole[arm.offset : arm.offset + arm.length]
            if len(tokens) != arm.length:
                kind = "answer" if written else "prompt"
                raise Refused(
                    f"{self.where}: a {field} span ends after the {kind} of {arm.sequence_id!r}."
                )
            yield at, arm, answer, tokens, written
            at += arm.length

    def _same(self, field: str, there: list[int], tokens: list[int], name: str) -> None:
        if there != tokens:
            raise Refused(
                f"{self.where}: its {field} doesn't have the tokens of {name!r} where it says so."
            )

    def check_input(self, d: types.Datum, spans: list[pb.ProvenanceSpan]) -> None:
        there = d.model_input.to_ints()
        for at, arm, _, tokens, _ in self._parts("model_input", spans, len(there)):
            self._same("model_input", there[at : at + arm.length], tokens, arm.sequence_id)

    def recorded(self, d: types.Datum, spans: list[pb.ProvenanceSpan]) -> types.Recorded:
        targets = d.loss_fn_inputs["target_tokens"].data
        advantages = np.asarray(d.loss_fn_inputs["advantages"].data)
        places: list[int] = []
        rows: list[tuple[np.ndarray, np.ndarray]] = []
        for at, arm, answer, tokens, written in self._parts("loss_fn_inputs", spans, len(targets)):
            if not written:
                continue  # scripts fill in anything there: it isn't trained on
            there = targets[at : at + arm.length]
            self._same("target_tokens", there, tokens, arm.sequence_id)
            top = types.Likely.model_validate(answer["recorded"]).unpack()
            rows.append(tuple(x[arm.offset : arm.offset + arm.length] for x in top))
            places += range(at, at + arm.length)
        rest = np.ones(len(targets), bool)
        rest[places] = False
        if np.any(advantages[rest] != 0):
            raise Refused(
                f"{self.where} has an advantage for a token that no answer wrote. "
                "stable_reinforce can only train written ones."
            )
        if not places:
            raise Refused(f"{self.where} has no written token.")
        k = max(tokens.shape[1] for tokens, _ in rows)
        wide = [(_widen(tokens, k, 0), _widen(logprobs, k, -np.inf)) for tokens, logprobs in rows]
        tokens, logprobs = (np.concatenate(x) for x in zip(*wide, strict=True))
        return types.Recorded.pack(tokens, logprobs, exact=False, places=places)


def _arm(span: pb.ProvenanceSpan):
    written = span.WhichOneof("span") == "sampled_tokens"
    return written, span.sampled_tokens if written else span.prompt_tokens


def _widen(x: np.ndarray, k: int, value: float) -> np.ndarray:
    return np.pad(x, ((0, 0), (0, k - x.shape[1])), constant_values=value)
