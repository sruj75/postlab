"""Tinker's messages ⇄ ours. The big ones are protobuf, the rest is JSON (``api.py``)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from google.protobuf.message import DecodeError

from postlab import _losses
from postlab import _types as types
from postlab.gateway.proto import tinker_public_pb2 as pb

MAX_NEW_TOKENS = 1024  # the engine's MAX_TOKENS
NO_TOKEN = -99999.0  # the SDK's sign for an empty place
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
    # For stable_reinforce: which answers each example's tokens are from.
    spans: list[tuple[Sequence[pb.ProvenanceSpan], Sequence[pb.ProvenanceSpan]]] | None = None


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
    if r.loss_fn not in _losses.KINDS:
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
    spans = None
    if r.loss_fn == "stable_reinforce":
        spans = [(d.model_input_spans, d.loss_fn_input_spans) for d in r.data]
        for i, both in enumerate(spans):
            if not all(both):
                raise Refused(
                    f"example {i + 1} doesn't say which answers its tokens are from. "
                    "stable_reinforce needs that: see Datum.with_provenance."
                )
    return ForwardBackward(r.model_id, r.seq_id, r.forward_only, ask, spans)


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


def read_sample(b: Mapping[str, Any]) -> types.Ask:
    prompt = read_prompt(b["prompt"])
    params = types.SamplingParams.model_validate(b["sampling_params"])
    if (params.max_tokens or 0) > MAX_NEW_TOKENS:
        raise Refused(f"PostLab writes up to {MAX_NEW_TOKENS:,} tokens per answer for now.")
    last_n, before = b.get("prompt_logprobs_last_n"), len(prompt) - 1
    if last_n is not None and not (b.get("prompt_logprobs") and 1 <= last_n <= before):
        raise Refused(
            f"prompt_logprobs_last_n needs include_prompt_logprobs, and is 1 to {before} here."
        )
    for name in ("topk_sample_logprobs", "topk_prompt_logprobs", "prompt_alt_tokens_k"):
        if not 0 <= (b.get(name) or 0) <= types.MOST_TOP:
            raise Refused(f"PostLab gives up to {types.MOST_TOP} for {name}.")
    targets = None
    if (t := b.get("target_prompt_logprobs")) is not None:
        targets = _targets(t, before)
    return types.Ask(
        prompt=prompt,
        num_samples=b.get("num_samples", 1),
        sampling_params=params,
        top=b.get("topk_sample_logprobs") or 0,
        prompt_logprobs=bool(b.get("prompt_logprobs")),
        prompt_last_n=last_n,
        prompt_top=b.get("topk_prompt_logprobs") or 0,
        prompt_targets=targets,
        prompt_others=b.get("prompt_alt_tokens_k") or 0,
        record=bool(b.get("record_stability_info")),
    )


def _targets(t: Mapping[str, Any], before: int) -> types.TensorData:
    """As a whole table, with -1 where nothing is asked."""
    try:
        rows, columns = t["shape"]
        if rows != before or not 0 < columns <= types.MOST_TOP:
            raise ValueError
        if (ends := t.get("sparse_crow_indices")) is None:
            table = np.asarray(t["data"], np.int64).reshape(rows, columns)
        else:
            table = np.full((rows, columns), -1, np.int64)
            table[np.repeat(np.arange(rows), np.diff(ends)), t["sparse_col_indices"]] = t["data"]
    except (ValueError, IndexError, TypeError, KeyError):
        raise Refused(
            f"target_prompt_logprobs needs {before} rows here, one for each token after the "
            f"first, with up to {types.MOST_TOP} token ids in each."
        ) from None
    return types.TensorData.from_numpy(table, "int64")


def write_sample(out: types.SampleResponse, targets: types.TensorData | None = None) -> bytes:
    msg = pb.SampleResponse()
    for s in out.sequences:
        one = msg.sequences.add(
            stop_reason=pb.STOP_REASON_STOP if s.stop_reason == "stop" else pb.STOP_REASON_LENGTH,
            tokens=np.asarray(s.tokens, "<i4").tobytes(),
            logprobs=np.asarray(s.logprobs or [], "<f4").tobytes(),
        )
        if s.top is not None:
            _write_top(one.topk_sampled_logprobs, *s.top.unpack())
    if out.prompt_logprobs is not None:
        found = np.asarray([math.nan if x is None else x for x in out.prompt_logprobs], "<f4")
        msg.prompt_logprobs = found.tobytes()
    if out.prompt_top is not None:
        # The prompt's first token has a row too, an empty one.
        tokens, logprobs = (np.pad(x, ((1, 0), (0, 0))) for x in out.prompt_top.unpack())
        logprobs[0] = -math.inf
        _write_top(msg.topk_prompt_logprobs, tokens, logprobs)
    if out.prompt_targets is not None:
        found, asked = out.prompt_targets.to_numpy(), targets.to_numpy() >= 0
        t = msg.target_prompt_logprobs
        t.dtype = pb.DTYPE_FLOAT32
        t.shape.extend(found.shape)
        t.dense = np.where(asked, found, math.nan).astype("<f4").tobytes()
    if out.prompt_others is not None:
        tokens, logprobs = out.prompt_others.unpack()
        for t, values, kind in (
            (msg.prompt_alt_tokens.tokens, tokens.astype("<i8"), pb.DTYPE_INT64),
            (msg.prompt_alt_tokens.logprobs, logprobs, pb.DTYPE_FLOAT32),
        ):
            t.dtype, t.dense = kind, values.tobytes()
            t.shape.extend(values.shape)
    return msg.SerializeToString()


def _write_top(msg: pb.TopkLogprobs, tokens: np.ndarray, logprobs: np.ndarray) -> None:
    known = np.isfinite(logprobs)
    msg.length, msg.k = tokens.shape
    msg.token_ids = np.where(known, tokens, 0).astype("<i4").tobytes()
    msg.logprobs = np.where(known, logprobs, NO_TOKEN).astype("<f4").tobytes()
