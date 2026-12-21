"""One training session: a base model with LoRA layers, a gradient buffer and an AdamW optimizer.

Tinker semantics: ``forward_backward`` adds to the gradient buffer, ``optim_step`` applies and
clears it. Every method runs on the engine's single worker thread (see ``app.py``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
from mlx.utils import tree_flatten, tree_map, tree_unflatten
from mlx_lm.tuner.utils import linear_to_lora_layers

from postlab import types
from postlab.engine.errors import APIError

LORA_SCALE = 20.0  # mlx-lm default; Tinker exposes no alpha/scale
LORA_DROPOUT = 0.0
MAX_SEQ_LEN = 2048

ModelFactory = Callable[[str], tuple[nn.Module, Any]]  # base_model -> (model, tokenizer)


def load_mlx_model(base_model: str) -> tuple[nn.Module, Any]:
    """Download (Hugging Face cache) and load. Loads from the snapshot's absolute path, so a
    folder that happens to be named like the model in the working directory is never used."""
    from huggingface_hub import snapshot_download
    from mlx_lm import load
    from mlx_lm.utils import DEFAULT_ALLOW_PATTERNS

    return load(snapshot_download(base_model, allow_patterns=DEFAULT_ALLOW_PATTERNS))


def cross_entropy_sum(
    logits: mx.array, targets: mx.array, weights: mx.array
) -> tuple[mx.array, mx.array]:
    """Return (loss_sum, per_token_logprobs). loss_sum = Σ w·(−logp[target])."""
    logits = logits.astype(mx.float32)
    logprobs = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
    target_logprobs = mx.take_along_axis(logprobs, targets[..., None], axis=-1).squeeze(-1)
    return -(target_logprobs * weights).sum(), target_logprobs


def _lora_keys(model: nn.Module, train_attn: bool, train_mlp: bool) -> set[str]:
    """Linear layers inside each transformer block, split into attention and MLP by path."""
    keys: set[str] = set()
    for block in model.layers:
        for path, module in block.named_modules():
            if not isinstance(module, (nn.Linear, nn.QuantizedLinear)):
                continue
            is_attn = "attn" in path or "attention" in path
            if (is_attn and train_attn) or (not is_attn and train_mlp):
                keys.add(path)
    return keys


@dataclass
class Batch:
    inputs: mx.array
    targets: mx.array
    weights: mx.array
    lengths: list[int]


def make_batch(data: list[types.Datum], max_seq_len: int = MAX_SEQ_LEN) -> Batch:
    rows = []
    for i, d in enumerate(data):
        tokens = d.model_input.to_ints()
        if "target_tokens" not in d.loss_fn_inputs:
            raise APIError(422, "invalid_request", f"data[{i}] has no target_tokens")
        targets = d.loss_fn_inputs["target_tokens"].data
        weights = (
            d.loss_fn_inputs["weights"].data
            if "weights" in d.loss_fn_inputs
            else [1.0] * len(targets)
        )
        if not (len(tokens) == len(targets) == len(weights)):
            raise APIError(
                422,
                "invalid_request",
                f"data[{i}]: model_input, target_tokens and weights must have equal length "
                f"({len(tokens)}, {len(targets)}, {len(weights)})",
            )
        if not 0 < len(tokens) <= max_seq_len:
            raise APIError(413, "too_large", f"data[{i}] length {len(tokens)} > {max_seq_len}")
        rows.append((tokens, targets, weights))
    n = max(len(r[0]) for r in rows)
    pad = lambda xs, v: [list(x) + [v] * (n - len(x)) for x in xs]  # noqa: E731
    return Batch(
        inputs=mx.array(pad([r[0] for r in rows], 0)),
        targets=mx.array(pad([r[1] for r in rows], 0)),
        weights=mx.array(pad([r[2] for r in rows], 0.0)),
        lengths=[len(r[0]) for r in rows],
    )


@dataclass
class Session:
    session_id: str
    base_model: str
    model: nn.Module
    tokenizer: Any
    model_info: dict[str, Any]
    request: types.CreateSessionRequest
    lora: dict[str, Any]
    grads: dict | None = None
    optimizer: optim.AdamW | None = None
    last_used: float = field(default_factory=time.monotonic)  # for idle unload (T12)
    # Host-side progress (the `train_step` log line): counted here, logged by the app.
    steps_done: int = 0
    tokens_seen: int = 0
    last_loss: float | None = None
    _loss_sum: float = 0.0
    _weight_sum: float = 0.0

    @classmethod
    def create(
        cls, session_id: str, req: types.CreateSessionRequest, factory: ModelFactory
    ) -> Session:
        model, tokenizer = factory(req.base_model)
        model.freeze()
        if req.seed is not None:
            mx.random.seed(req.seed)
        keys = _lora_keys(model, req.train_attn, req.train_mlp)
        unembed = req.train_unembed and isinstance(
            getattr(model, "lm_head", None), (nn.Linear, nn.QuantizedLinear)
        )
        if unembed:
            keys.add("lm_head")  # top-level key: stock linear_to_lora_layers converts it too
        lora = {"rank": req.rank, "scale": LORA_SCALE, "dropout": LORA_DROPOUT, "keys": keys}
        if keys:
            linear_to_lora_layers(model, num_layers=len(model.layers), config=lora)
        trainable = sum(v.size for _, v in tree_flatten(model.trainable_parameters()))
        if trainable == 0:
            raise APIError(422, "invalid_request", "no layers selected for LoRA")
        info = {
            "base_model": req.base_model,
            "rank": req.rank,
            "scale": LORA_SCALE,
            "dropout": LORA_DROPOUT,
            "train_attn": req.train_attn,
            "train_mlp": req.train_mlp,
            "unembed_lora": unembed,
            "trainable_params": trainable,
        }
        return cls(session_id, req.base_model, model, tokenizer, info, req, lora)

    def adapter_config(self) -> dict[str, Any]:
        """``adapter_config.json`` in mlx-lm's format, so ``mlx_lm.load(adapter_path=…)`` works."""
        lora = {**self.lora, "keys": sorted(self.lora["keys"])}
        return {
            "fine_tune_type": "lora",
            "model": self.base_model,
            "num_layers": len(self.model.layers),
            "lora_parameters": lora,
            "postlab": {"create_request": self.request.model_dump(mode="json")},
        }

    def adapter_weights(self) -> dict[str, mx.array]:
        return dict(tree_flatten(self.model.trainable_parameters()))

    def load_adapter_weights(self, weights: dict[str, mx.array]) -> None:
        expected = {k: v.shape for k, v in self.adapter_weights().items()}
        got = {k: v.shape for k, v in weights.items()}
        if got != expected:
            raise APIError(422, "invalid_request", "checkpoint does not match this model")
        self.model.load_weights(list(weights.items()), strict=False)
        mx.eval(self.model.trainable_parameters())

    def optimizer_state(self) -> dict[str, mx.array] | None:
        return dict(tree_flatten(self.optimizer.state)) if self.optimizer is not None else None

    def load_optimizer_state(self, state: dict[str, mx.array]) -> None:
        self.optimizer = optim.AdamW(learning_rate=0.0)  # hyperparameters come with optim_step
        self.optimizer.state = tree_unflatten(list(state.items()))

    def _loss(self, model: nn.Module, batch: Batch) -> tuple[mx.array, mx.array]:
        return cross_entropy_sum(model(batch.inputs), batch.targets, batch.weights)

    def _output(self, loss: mx.array, logprobs: mx.array, batch: Batch):
        outputs = [
            {"logprobs": types.TensorData.from_numpy(_np(logprobs[i, :n]), dtype="float32")}
            for i, n in enumerate(batch.lengths)
        ]
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord",
            loss_fn_outputs=outputs,
            metrics={"loss:sum": loss.item()},
        )

    def forward(self, data: list[types.Datum]) -> types.ForwardBackwardOutput:
        """Loss and logprobs only: no gradients, nothing in the session changes."""
        self.last_used = time.monotonic()
        batch = make_batch(data)
        loss, logprobs = self._loss(self.model, batch)
        mx.eval(loss, logprobs)
        return self._output(loss, logprobs, batch)

    def forward_backward(self, data: list[types.Datum]) -> types.ForwardBackwardOutput:
        self.last_used = time.monotonic()
        batch = make_batch(data)
        (loss, logprobs), grads = nn.value_and_grad(self.model, self._loss)(self.model, batch)
        if self.grads is None:
            self.grads = grads
        else:
            self.grads = tree_map(lambda a, b: a + b, self.grads, grads)
        mx.eval(loss, logprobs, self.grads)
        self.tokens_seen += sum(batch.lengths)
        self._loss_sum += loss.item()
        self._weight_sum += batch.weights.sum().item()
        return self._output(loss, logprobs, batch)

    def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        self.last_used = time.monotonic()
        if self.grads is None:
            raise APIError(422, "invalid_request", "optim_step called with no gradients")
        grads = self.grads
        metrics: dict[str, float] = {}
        if params.grad_clip_norm > 0:
            grads, norm = optim.clip_grad_norm(grads, params.grad_clip_norm)
            metrics["grad_norm"] = norm.item()
        if self.optimizer is None:
            self.optimizer = optim.AdamW(learning_rate=params.learning_rate)
        opt = self.optimizer
        opt.learning_rate = params.learning_rate
        opt.betas = [params.beta1, params.beta2]
        opt.eps = params.eps
        opt.weight_decay = params.weight_decay
        opt.update(self.model, grads)
        mx.eval(self.model.trainable_parameters(), opt.state)
        self.grads = None
        self.steps_done += 1
        self.last_loss = self._loss_sum / self._weight_sum if self._weight_sum > 0 else None
        self._loss_sum = self._weight_sum = 0.0
        return types.OptimStepResponse(metrics=metrics or None)


def _np(x: mx.array):
    import numpy as np

    return np.array(x.astype(mx.float32))
