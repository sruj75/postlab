"""Tinker's messages ⇄ ours. The big ones are protobuf, the rest is JSON (``api.py``)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from google.protobuf.message import DecodeError

from postlab import _losses
from postlab import _types as types
from postlab.gateway.proto import tinker_public_pb2 as pb

MAX_TOKENS_PER_EXAMPLE = 2048  # the engine's MAX_SEQ_LEN, which can't be imported without PyTorch
# A failed call only has a message, and our own recipes have to tell these two from the others.
STOPPED = "You stopped this run in PostLab."
KEPT = "Saved states are kept for 24 hours."
AGAIN = "The same run goes on in a new session."  # a recipe's, after a call that failed
_NUMPY = {pb.DTYPE_FLOAT32: "<f4", pb.DTYPE_INT64: "<i8", pb.DTYPE_INT32: "<i4"}


class Refused(Exception):
    """The script asked for something that can't be done. The message is what it's told."""


def not_yet(what: str) -> Refused:
    return Refused(f"PostLab doesn't support {what} yet.")


@dataclass
class ForwardBackward:
    model_id: str
    seq_id: int
    forward_only: bool
    ask: types.ForwardBackwardRequest


def _tokens(chunk: pb.Chunk) -> list[int]:
    if chunk.WhichOneof("chunk") != "encoded_text":
        raise not_yet("images or sound")
    return np.frombuffer(chunk.encoded_text.tokens, "<i4").tolist()


def _tensor(where: str, name: str, t: pb.Tensor) -> types.TensorData:
    if t.dtype not in _NUMPY:
        raise Refused(f"{where}: {name} has an unknown number format.")
    kind, shape = _NUMPY[t.dtype], tuple(t.shape)
    try:
        if t.HasField("sparse_csr"):  # a table whose zeros were left out
            rows, columns = shape
            if rows * columns > MAX_TOKENS_PER_EXAMPLE * types.MOST_TOP:
                raise ValueError
            ends = np.frombuffer(t.sparse_csr.crow_indices, "<i8")
            row = np.repeat(np.arange(rows), np.diff(ends))
            values = np.zeros(shape, kind)
            values[row, np.frombuffer(t.sparse_csr.col_indices, "<i8")] = np.frombuffer(
                t.sparse_csr.values, kind
            )
        else:
            values = np.frombuffer(t.dense, kind)
            values = values.reshape(shape) if shape else values
    except (ValueError, IndexError):
        raise Refused(f"{where}: {name} doesn't have the shape it says.") from None
    return types.TensorData.from_numpy(values, types.KEY_TO_TYPE[name])


def _datum(i: int, d: pb.Datum, loss: str) -> types.Datum:
    where = f"example {i + 1}"
    try:
        _losses.check_inputs(loss, d.loss_fn_inputs, where)
    except _losses.BadLoss as e:
        raise Refused(str(e)) from None
    tokens = [t for chunk in d.model_input for t in _tokens(chunk)]
    inputs = {name: _tensor(where, name, t) for name, t in d.loss_fn_inputs.items()}
    for name, t in inputs.items():
        if t.shape[0] != len(tokens):
            raise Refused(f"{where} has {len(tokens)} tokens but {t.shape[0]} {name}.")
        if len(t.shape) > 1 and (loss != "cross_entropy" or not 0 < t.shape[1] <= types.MOST_TOP):
            raise Refused(f"{where}: {name} has the shape {t.shape}, which {loss} can't use.")
        if not all(map(math.isfinite, t.data)):
            raise Refused(f"{where}: {name} has a value that isn't a number.")
    if not tokens:
        raise Refused(f"{where} is empty.")
    if len(tokens) > MAX_TOKENS_PER_EXAMPLE:
        raise Refused(
            f"{where} is {len(tokens):,} tokens long. PostLab trains examples of up to "
            f"{MAX_TOKENS_PER_EXAMPLE:,} tokens for now, and never cuts one short."
        )
    return types.Datum(model_input=types.ModelInput.from_ints(tokens), loss_fn_inputs=inputs)


def read_forward_backward(body: bytes) -> ForwardBackward:
    r = pb.ForwardBackwardRequest()
    try:
        r.ParseFromString(body)
    except DecodeError:
        raise Refused("PostLab can't read the request.") from None
    if r.loss_fn not in _losses.KINDS or r.loss_fn == "stable_reinforce":
        raise not_yet(f"the loss {r.loss_fn!r}")
    # Newer SDKs send the settings twice. Only the second kind can hold words.
    config: dict[str, float | str] = dict(r.loss_fn_config)
    for name, v in r.loss_fn_config_v2.items():
        config[name] = v.text if v.WhichOneof("value") == "text" else v.number
    try:
        _losses.settings_of(r.loss_fn, config)
    except _losses.BadLoss as e:
        raise Refused(str(e)) from None
    if not r.data:
        raise Refused("There are no examples in this call.")
    data = [_datum(i, d, r.loss_fn) for i, d in enumerate(r.data)]
    if len({tuple(d.loss_fn_inputs["target_tokens"].shape[1:]) for d in data}) > 1:
        raise Refused("The examples have different numbers of target_tokens at each position.")
    ask = types.ForwardBackwardRequest(data=data, loss_fn=r.loss_fn, loss_fn_config=config or None)
    return ForwardBackward(r.model_id, r.seq_id, r.forward_only, ask)


def write_forward_backward(out: types.ForwardBackwardOutput) -> bytes:
    msg = pb.ForwardBackwardOutput(loss_fn_output_type=out.loss_fn_output_type)
    for name, value in out.metrics.items():
        msg.metrics[name] = value
    record = msg.loss_fn_outputs.add()
    record.num_datums = len(out.loss_fn_outputs)
    for name in out.loss_fn_outputs[0]:
        rows = [np.asarray(o[name].data, "<f4").tobytes() for o in out.loss_fn_outputs]
        field = record.fields[name]
        field.data = b"".join(rows)
        field.offsets = np.cumsum([0, *map(len, rows)]).astype("<i8").tobytes()
        field.dtype = pb.DTYPE_FLOAT32
        field.trailing_shape.extend((out.loss_fn_outputs[0][name].shape or [0])[1:])
    return msg.SerializeToString()


def read_prompt(prompt: Mapping[str, Any]) -> list[int]:
    tokens: list[int] = []
    for chunk in prompt.get("chunks", []):
        if chunk.get("type", "encoded_text") != "encoded_text":
            raise not_yet("images or sound")
        tokens += chunk["tokens"]
    if not tokens:
        raise Refused("The prompt is empty.")
    return tokens


def write_sample(out: types.SampleResponse, prompt_last_n: int | None = None) -> bytes:
    msg = pb.SampleResponse()
    for s in out.sequences:
        msg.sequences.add(
            stop_reason=pb.STOP_REASON_STOP if s.stop_reason == "stop" else pb.STOP_REASON_LENGTH,
            tokens=np.asarray(s.tokens, "<i4").tobytes(),
            logprobs=np.asarray(s.logprobs or [], "<f4").tobytes(),
        )
    if out.prompt_logprobs is not None:
        found = np.asarray([math.nan if x is None else x for x in out.prompt_logprobs], "<f4")
        if prompt_last_n is not None:
            found[: len(found) - prompt_last_n] = math.nan
        msg.prompt_logprobs = found.tobytes()
    return msg.SerializeToString()
