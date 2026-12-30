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
MOST_TOP = 128
_NP_DTYPE = {"int64": np.int64, "float32": np.float32}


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


class Recorded(_Wire):
    """What was recorded while a text was written: at each of its places, the most likely tokens
    and how likely they were. Packed, because there are 32 for every token."""

    places: list[int]  # which targets these are, in this order
    packed: bytes

    @classmethod
    def pack(cls, places: list[int], tokens: np.ndarray, logprobs: np.ndarray) -> Recorded:
        rows = tokens.astype("<i4").tobytes() + logprobs.astype("<f2").tobytes()
        return cls(places=places, packed=base64.b64encode(zlib.compress(rows, 1)))

    def unpack(self) -> tuple[np.ndarray, np.ndarray]:
        """(places, likely tokens), and as many log-probabilities: -inf where there's no token."""
        n = len(self.places)
        rows = zlib.decompressobj().decompress(base64.b64decode(self.packed), n * MOST_TOP * 6 + 1)
        k, rest = divmod(len(rows), n * 6) if n else (0, 0)
        if n and (rest or not 0 < k <= MOST_TOP):
            raise ValueError("a recording doesn't fit its text")
        split = n * k * 4
        return (
            np.frombuffer(rows[:split], "<i4").reshape(n, k),
            np.frombuffer(rows[split:], "<f2").reshape(n, k),
        )


class Datum(_Wire):
    model_input: ModelInput
    loss_fn_inputs: dict[str, TensorData] = Field(default_factory=dict)
    # PostLab's own, for stable_reinforce. Left out where there is none, as before 0.7.
    recorded: Recorded | None = Field(default=None, exclude_if=lambda r: r is None)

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


class SaveWeightsResponse(_Wire):
    path: str
    type: Literal["save_weights", "save_weights_for_sampler"] | None = None


class SampledSequence(_Wire):
    stop_reason: StopReason
    sequence_id: str
    tokens: list[int]
    logprobs: list[float] | None = None


class SampleResponse(_Wire):
    sequences: list[SampledSequence]
    prompt_logprobs: list[float | None] | None = None  # the first token has none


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


class CreateSessionResponse(_Wire):
    session_id: str
    model_info: dict[str, Any]


class FromStateRequest(_Wire):
    path: str
    with_optimizer: bool = False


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


class OptimStepRequest(_Wire):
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


class ErrorDetail(_Wire):
    code: str
    message: str


class ErrorResponse(_Wire):
    error: ErrorDetail
