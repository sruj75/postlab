"""Wire types shared by the engine and the SDK.

Field names, defaults and helpers mirror Tinker SDK v0.43.0 (Apache-2.0) so training loops
written for Tinker read the same. ``_losses.py`` says what each loss needs.
"""

from __future__ import annotations

import base64
import math
import zlib
from typing import Any, Literal

import numpy as np
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

TensorDtype = Literal["int64", "float32"]
LossFnType = Literal[
    "cross_entropy", "importance_sampling", "ppo", "cispo", "dro", "gspo", "stable_reinforce"
]
StopReason = Literal["length", "stop"]

# Tinker's per-key dtypes.
KEY_TO_TYPE: dict[str, TensorDtype] = {
    "target_tokens": "int64",
    "weights": "float32",
    "logprobs": "float32",
    "advantages": "float32",
    "sequence_ratio_mask": "float32",
}
MOST_NEW_TOKENS = 4096  # in one answer
MOST_TOP = 128
_NP_DTYPE = {"int64": np.int64, "float32": np.float32}


HOLD_S = 20.0  # for so long a Mac keeps itself for a run that needs several
TICKET = "postlab-ticket"  # a header: which attempt to get several Macs this call belongs to
COMPUTE_MS = "postlab-compute-ms"  # a header of the engine's answers: how long it computed


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TensorData(_Wire):
    """A flat list of numbers plus dtype and shape (Tinker's dense ``TensorData``)."""

    data: list[int | float]
    dtype: TensorDtype
    shape: list[int] | None = None

    @model_validator(mode="after")
    def _normalize(self) -> TensorData:
        if self.shape is not None and math.prod(self.shape) != len(self.data):
            raise ValueError(f"shape {self.shape} does not match {len(self.data)} values")
        cast = int if self.dtype == "int64" else float
        if cast is int and any(x != int(x) for x in self.data):
            raise ValueError("int64 tensor contains non-integer values")
        self.data = [cast(x) for x in self.data]
        return self

    @classmethod
    def from_numpy(cls, array: np.ndarray, dtype: TensorDtype | None = None) -> TensorData:
        if dtype is None:
            dtype = "int64" if array.dtype.kind in "iu" else "float32"
        arr = np.asarray(array, dtype=_NP_DTYPE[dtype])
        return cls(data=arr.flatten().tolist(), dtype=dtype, shape=list(arr.shape))

    def to_numpy(self) -> np.ndarray:
        arr = np.asarray(self.data, dtype=_NP_DTYPE[self.dtype])
        return arr.reshape(self.shape) if self.shape is not None else arr

    def tolist(self) -> list[Any]:
        return self.to_numpy().tolist()


class EncodedTextChunk(_Wire):
    tokens: list[int]
    type: Literal["encoded_text"] = "encoded_text"

    @property
    def length(self) -> int:
        return len(self.tokens)


class ModelInput(_Wire):
    chunks: list[EncodedTextChunk]

    @classmethod
    def from_ints(cls, tokens: list[int]) -> ModelInput:
        return cls(chunks=[EncodedTextChunk(tokens=list(tokens))])

    @classmethod
    def empty(cls) -> ModelInput:
        return cls(chunks=[])

    def to_ints(self) -> list[int]:
        return [t for chunk in self.chunks for t in chunk.tokens]

    @property
    def length(self) -> int:
        return sum(chunk.length for chunk in self.chunks)

    def append(self, chunk: EncodedTextChunk) -> ModelInput:
        return ModelInput(chunks=[*self.chunks, chunk])

    def append_int(self, token: int) -> ModelInput:
        return self.append(EncodedTextChunk(tokens=[token]))


def _if_any() -> Any:
    """Left out where there is none."""
    return Field(default=None, exclude_if=lambda value: value is None)


def _if_so() -> Any:
    """Left out if it isn't so."""
    return Field(default=False, exclude_if=lambda value: not value)


class Likely(_Wire):
    """The most likely tokens at each of some places, and how likely they are. Packed, because
    there are many for every place."""

    rows: int
    packed: bytes
    exact: bool = True  # 32 bits for each log-probability, and otherwise 16

    @classmethod
    def pack(cls, tokens: np.ndarray, logprobs: np.ndarray, exact: bool = True, **more: Any):
        kind = "<f4" if exact else "<f2"
        rows = tokens.astype("<i4").tobytes() + logprobs.astype(kind).tobytes()
        packed = base64.b64encode(zlib.compress(rows, 1))
        return cls(rows=len(tokens), packed=packed, exact=exact, **more)

    def unpack(self) -> tuple[np.ndarray, np.ndarray]:
        """Tokens and log-probabilities, (places, how many at each). -inf where there's no token."""
        n, size = self.rows, 8 if self.exact else 6
        most = n * MOST_TOP * size + 1
        packed = zlib.decompressobj()
        raw = packed.decompress(base64.b64decode(self.packed), most)
        k, rest = divmod(len(raw), n * size) if n > 0 else (0, len(raw))
        if not packed.eof or rest or not (0 < k <= MOST_TOP or n == 0):
            raise ValueError("the packed tokens don't have the size they say")
        split = n * k * 4
        return (
            np.frombuffer(raw[:split], "<i4").reshape(n, k),
            np.frombuffer(raw[split:], "<f4" if self.exact else "<f2").reshape(n, k),
        )


class Recorded(Likely):
    """What was recorded while a text was written, for each of its written tokens."""

    exact: bool = False
    places: list[int]  # which targets of the example these are, in this order


class Datum(_Wire):
    model_input: ModelInput
    loss_fn_inputs: dict[str, TensorData] = Field(default_factory=dict)
    # PostLab's own, for stable_reinforce. Left out where there is none, as before 0.7.
    recorded: Recorded | None = _if_any()

    @field_validator("loss_fn_inputs", mode="before")
    @classmethod
    def _coerce_arrays(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        out = {}
        for key, v in value.items():
            if key not in KEY_TO_TYPE:
                allowed = sorted(KEY_TO_TYPE)
                raise ValueError(f"unsupported loss_fn_inputs key {key!r} (allowed: {allowed})")
            if isinstance(v, (list, np.ndarray)):
                v = TensorData.from_numpy(np.asarray(v), dtype=KEY_TO_TYPE[key])
            out[key] = v
        return out


class AdamParams(_Wire):
    learning_rate: float = Field(default=1e-4, ge=0)
    beta1: float = 0.9
    beta2: float = 0.95
    eps: float = 1e-12
    weight_decay: float = 0.0
    grad_clip_norm: float = 0.0


class SamplingParams(_Wire):
    max_tokens: int | None = None
    seed: int | None = None
    stop: str | list[str] | list[int] | None = None
    temperature: float = 1.0
    top_k: int = -1
    top_p: float = 1.0


class ForwardBackwardOutput(_Wire):
    loss_fn_output_type: str
    loss_fn_outputs: list[dict[str, TensorData]]
    metrics: dict[str, float] = Field(default_factory=dict)


class OptimStepResponse(_Wire):
    metrics: dict[str, float] | None = None
    fingerprints: list[str] | None = _if_any()  # if they were asked for


class SaveWeightsResponse(_Wire):
    path: str
    type: Literal["save_weights", "save_weights_for_sampler"] | None = None


class SampledSequence(_Wire):
    stop_reason: StopReason
    sequence_id: str
    tokens: list[int]
    logprobs: list[float] | None = None
    top: Likely | None = _if_any()
    recorded: Likely | None = _if_any()  # for stable_reinforce


class SampleResponse(_Wire):
    sequences: list[SampledSequence]
    prompt_logprobs: list[float | None] | None = None  # the first token has none
    # For the prompt from its second token on:
    prompt_top: Likely | None = _if_any()
    prompt_targets: TensorData | None = _if_any()
    prompt_others: Likely | None = _if_any()


class ModelData(_Wire):
    arch: str | None = None
    model_name: str | None = None
    tokenizer_id: str | None = None


class GetInfoResponse(_Wire):
    """``TrainingClient.get_info()``; the subset of Tinker's fields PostLab knows."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    type: Literal["get_info"] | None = None
    model_data: ModelData
    model_id: str
    is_lora: bool | None = None
    lora_rank: int | None = None
    model_name: str | None = None


# --- Request and response bodies of the engine's HTTP API (SPEC-engine) ---


class CreateSessionRequest(_Wire):
    base_model: str
    rank: int = Field(default=32, ge=1, le=256)
    lora_alpha: int | None = Field(default=None, ge=1)  # None: PostLab's own, 20 × rank
    seed: int | None = None
    train_mlp: bool = True
    train_attn: bool = True
    train_unembed: bool = True
    # For a run on another Mac, which goes on without it too. Any run may take its place.
    helping: bool = _if_so()
    # Only these of the model's layers: from the first, up to but not with the second. Other Macs
    # have the rest.
    layers: tuple[int, int] | None = _if_any()


class MeasureResponse(_Wire):
    speed: float  # only to compare Macs


class CreateSessionResponse(_Wire):
    session_id: str
    model_info: dict[str, Any]


class FromStateRequest(_Wire):
    path: str
    with_optimizer: bool = False
    layers: tuple[int, int] | None = _if_any()  # only these of a whole state


class Ok(_Wire):
    ok: bool


class StateFile(_Wire):
    bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class StateAbout(_Wire):
    """A saved state that goes from one Mac to another: how its session was made, and its files."""

    kind: Literal["weights", "sampler_weights"]
    request: CreateSessionRequest
    files: dict[str, StateFile]


class PeopleRequest(_Wire):
    """Which Macs may use this one, and whose they are. Only from the app on this Mac."""

    macs: dict[str, str]


class DeleteSessionResponse(_Wire):
    session_id: str


class ForwardBackwardRequest(_Wire):
    data: list[Datum] = Field(min_length=1)
    loss_fn: LossFnType
    loss_fn_config: dict[str, float | str] | None = None


# Several Macs that train one run together: who does what is up to the gateway.


class Member(_Wire):
    """One of the Macs, as another of them reaches it. Whose it is doesn't concern them."""

    session_id: str
    mac: str = ""  # its ID
    addresses: list[str] = []  # as it says itself
    # Only in tests, where all are on one Mac:
    url: str = ""
    key: str = ""


Layers = tuple[int, int]  # from the first, up to but not with the second


class TeamRequest(_Wire):
    macs: list[str]  # IDs of the others


class TeamResponse(_Wire):
    addresses: list[str]  # of the Mac that's asked


class ReachRequest(_Wire):
    to: list[Member]


class ReachResponse(_Wire):
    bytes_per_s: list[float | None]  # None: there's no direct way


class PartRequest(_Wire):
    """Some layers' work for a group of examples. ``before`` and ``after`` have the layers around
    them."""

    group: str = Field(pattern=r"^[\w.-]{1,80}$")
    layers: Layers
    data: list[Datum] = Field(min_length=1)
    loss_fn: LossFnType = "cross_entropy"
    loss_fn_config: dict[str, float | str] | None = None
    scale: float = Field(default=1.0, gt=0, le=1)
    forward_only: bool = False
    before: Member | None = None
    after: Member | None = None


class PartResponse(_Wire):
    good: bool  # if not on every Mac, all of them do the group again at a smaller scale
    output: ForwardBackwardOutput | None = None  # from the Mac with the last layer


class SettleRequest(_Wire):
    groups: dict[str, bool]  # whether each counts


class Ring(_Wire):
    """The Macs that have these layers, in the order they pass gradients on."""

    layers: Layers
    members: list[Member] = Field(min_length=1)
    place: int = Field(ge=0)  # of the Mac that's asked


class AddUpRequest(_Wire):
    name: str = Field(pattern=r"^[\w.-]{1,80}$")
    rings: list[Ring]


class AddUpResponse(_Wire):
    squares: list[float]  # of all gradients of each ring's layers, added up
    bytes_per_s: float | None = None  # on the way to the next Mac, if it was enough to tell


class CopyRequest(_Wire):
    """These layers as they are on ``sender``. None: that's you, and ``to`` are the others."""

    name: str = Field(pattern=r"^[\w.-]{1,80}$")
    layers: Layers
    sender: Member | None = None
    to: list[Member] = []


class OptimStepRequest(_Wire):
    # How long the whole gradient is, if other Macs have some of it.
    grad_norm: float | None = _if_any()
    # After the step: these layers' weights are the same on all Macs that have them.
    fingerprints_of: list[Layers] | None = _if_any()
    adam_params: AdamParams = Field(default_factory=AdamParams)


class SaveRequest(_Wire):
    name: str = Field(pattern=r"^[\w.-]{1,64}$")


class SampleRequest(_Wire):
    model_path: str | None = None
    base_model: str | None = None
    prompt: ModelInput
    num_samples: int = Field(default=1, ge=1, le=8)
    sampling_params: SamplingParams = Field(default_factory=SamplingParams)
    prompt_logprobs: bool = False  # also how likely the model found each token of the prompt

    @model_validator(mode="after")
    def _exactly_one_model(self) -> SampleRequest:
        if (self.model_path is None) == (self.base_model is None):
            raise ValueError("set exactly one of model_path or base_model")
        return self


class Ask(_Wire):
    """Answers to one prompt. Each depends on the seed and its number only, so any Mac can write
    any of them."""

    prompt: list[int] = Field(min_length=1)
    num_samples: int = Field(default=1, ge=1, le=1024)
    first: int = 0  # the number of the first of these answers
    sampling_params: SamplingParams = Field(default_factory=SamplingParams)
    top: int = Field(default=0, ge=0, le=MOST_TOP)  # the likeliest tokens at each written one
    record: bool = False  # what stable_reinforce needs
    prompt_logprobs: bool = False
    prompt_last_n: int | None = Field(default=None, ge=1)  # only for so many tokens at the end
    prompt_top: int = Field(default=0, ge=0, le=MOST_TOP)
    prompt_targets: TensorData | None = None  # (tokens after the first, how many): -1 for none
    prompt_others: int = Field(default=0, ge=0, le=MOST_TOP)  # drawn at each place


class AnswersRequest(_Wire):
    model_path: str | None = None
    base_model: str | None = None
    asks: list[Ask] = Field(min_length=1, max_length=1024)
    session_id: str | None = None  # only with this one, not with the next one there
    id: str | None = Field(
        default=None, pattern=r"^[\w-]{1,64}$"
    )  # to say it's not needed any more

    @model_validator(mode="after")
    def _exactly_one_model(self) -> AnswersRequest:
        if (self.model_path is None) == (self.base_model is None):
            raise ValueError("set exactly one of model_path or base_model")
        return self


class AnswersResponse(_Wire):
    answers: list[SampleResponse]
    seconds: float | None = None  # that the writing took, without the way here


class NotNeededResponse(_Wire):
    tokens_per_s: float | None  # how fast it was so far. None: it hadn't begun, or was done


class HealthResponse(_Wire):
    ok: bool
    version: str


class InfoResponse(_Wire):
    model_config = ConfigDict(extra="ignore")  # a newer PostLab may say more

    chip: str
    memory_gb: float
    macos: str
    engine: str  # what runs the model, for example "torch 2.16.0"
    busy: bool
    on_battery: bool
    only_on_power: bool = True  # new jobs refused while on_battery
    battery_low: bool = False  # on battery below 40% without only_on_power: new jobs refused
    max_model_gb: float
    version: str = ""  # PostLab's, there
    yours: bool = False  # it's busy with a run of whoever asks
    helping: bool = False  # it works for a run on another Mac, but it's free for any run
    available: bool = True  # for others


class OfferRequest(_Wire):
    """What a Mac's owner lets others have right now, as their app sees it."""

    available: bool
    room_gb: float = Field(ge=0)


class ErrorDetail(_Wire):
    code: str
    message: str


class ErrorResponse(_Wire):
    error: ErrorDetail
