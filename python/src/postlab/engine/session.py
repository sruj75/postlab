"""One training session: a base model with LoRA layers, a gradient buffer and an AdamW optimizer.

Tinker semantics: ``forward_backward`` adds to the gradient buffer, ``optim_step`` applies and
clears it. Every method runs on the engine's single worker thread (see ``app.py``).
"""

from __future__ import annotations

import hashlib
import math
import os
import secrets
import sys
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from peft import LoraConfig, PeftModel, get_peft_model
from torch import Tensor, nn
from torch.utils.checkpoint import checkpoint

from postlab import _losses
from postlab import _types as types
from postlab._losses import Settings
from postlab._types import LossFnType
from postlab.engine import device, losses
from postlab.engine.errors import APIError

# For the app's own jobs, whose learning rate was chosen with it. PEFT's lora_alpha = scale × rank.
# A request can name another alpha: Tinker always uses 32.
LORA_SCALE = 20
LORA_DROPOUT = 0.0
MAX_SEQ_LEN = 2048
# 4-bit layers compute in float16 on a Mac, which ends at 65504. The gradients of a normal job stay
# far below, but now and then one doesn't. Then they're computed again at the next of these scales.
GRAD_SCALES = (1.0, 2.0**-6, 2.0**-12)
# What a model needs from its repository. Weights only as safetensors, and never any code.
MODEL_FILES = ["*.json", "*.safetensors", "*.txt", "*.jinja", "tokenizer.model"]

ModelFactory = Callable[[str], tuple[nn.Module, Any]]  # base_model -> (model, tokenizer)


def download(base_model: str) -> str:
    """Into the Hugging Face cache, unless it's there. Returns the folder's absolute path."""
    from huggingface_hub import snapshot_download

    return snapshot_download(base_model, allow_patterns=MODEL_FILES)


def load_model(base_model: str) -> tuple[nn.Module, Any]:
    """Loads from the snapshot's absolute path, so a folder that happens to be named like the model
    in the working directory is never used."""
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

    path = download(base_model)
    # One thread reads the weights. With several, two can deadlock inside safetensors 0.8.0 the
    # first time they read, and the job hangs forever (seen once, 2026-12-24).
    os.environ["HF_DEACTIVATE_ASYNC_LOAD"] = "1"
    where = device.pick()
    if (why := device.prepare_4bit()) is not None:
        print(f"Training without the fast Metal kernels: {why}", file=sys.stderr, flush=True)
    config = AutoConfig.from_pretrained(path, trust_remote_code=False)
    dtype = torch.bfloat16
    if where.type == "mps":  # the files ask for bfloat16, which is 1.4 times slower on an M2
        dtype = torch.float16
        config.quantization_config["bnb_4bit_compute_dtype"] = "float16"
    model = AutoModelForCausalLM.from_pretrained(
        path,
        config=config,
        dtype=dtype,
        device_map={"": where},
        use_safetensors=True,
        trust_remote_code=False,
    )
    return model, AutoTokenizer.from_pretrained(path, trust_remote_code=False)


# Memory, which a Mac has little of. Scores for every word in the vocabulary are big (2 to 3 MB per
# token), so only this many tokens have them at the same time.
SCORED_AT_ONCE = 128
# Models whose scores are just the last layer times the output matrix. Others are left to do it
# their own way: Gemma 2, for example, squeezes them afterwards.
PLAIN_SCORES = {"llama", "qwen2", "qwen3"}
MIN_TOKENS_AT_ONCE, MAX_TOKENS_AT_ONCE = 256, 2048  # more at once isn't faster


def likelihoods(logits: Tensor, tokens: Tensor) -> Tensor:
    """The log-probability of each of these tokens. ``tokens``: (positions, how many at each)."""
    if tokens.shape[1] == 1:
        return -F.cross_entropy(logits.float(), tokens[:, 0], reduction="none")[:, None]
    return logits.float().log_softmax(-1).gather(1, tokens)


def _settings(loss: str, config: Settings | None) -> Settings:
    try:
        return _losses.settings_of(loss, config)
    except _losses.BadLoss as e:
        raise _invalid(str(e)) from None


def _not_finite() -> APIError:
    message = "The training's numbers got too large to compute with. Try a lower learning rate."
    return APIError(422, "not_finite", message)


def _finite(loss: float) -> float:
    if not math.isfinite(loss):
        raise _not_finite()
    return loss


def _lora_targets(model: nn.Module, train_attn: bool, train_mlp: bool) -> set[str]:
    """Names of the linear layers inside the transformer blocks, split into attention and MLP."""
    names: set[str] = set()
    for path, module in model.get_decoder().layers.named_modules():
        if isinstance(module, nn.Linear):  # bitsandbytes' 4-bit layer is one too
            is_attn = "attn" in path or "attention" in path
            if (is_attn and train_attn) or (not is_attn and train_mlp):
                names.add(path.rpartition(".")[2])
    return names


def _set_starting_weights(params: dict[str, nn.Parameter], seed: int | None) -> None:
    """PEFT's own starting weights (lora_A even between ±1/√inputs, lora_B zero), except that each
    layer draws from the seed and its own name. So it starts the same on whichever Mac holds it,
    whatever other layers that Mac has."""
    if seed is None:
        seed = secrets.randbits(63)
    for name, p in params.items():
        if "lora_A" not in name:
            continue
        own = int.from_bytes(hashlib.sha256(f"{seed}/{name}".encode()).digest()[:8], "big") >> 1
        rng = torch.Generator().manual_seed(own)
        limit = p.shape[1] ** -0.5
        start = torch.empty(p.shape, dtype=torch.float32).uniform_(-limit, limit, generator=rng)
        p.data.copy_(start)


@dataclass
class Batch:
    inputs: Tensor
    targets: Tensor  # one per token; with cross_entropy there may be several, with a weight each
    weights: Tensor  # of the targets. With the other losses: 1 where there's an advantage
    lengths: list[int]
    real: Tensor  # 1, and 0 for what only fills up a shorter example
    more: dict[str, Tensor] = field(default_factory=dict)  # what the other losses need
    top_tokens: Tensor | None = None  # the likely ones at each token, recorded while writing


def _invalid(message: str) -> APIError:
    return APIError(422, "invalid_request", message)


def make_batch(
    data: list[types.Datum],
    max_seq_len: int = MAX_SEQ_LEN,
    where: torch.device | str = "cpu",
    loss: LossFnType = "cross_entropy",
    known: float = math.inf,
) -> Batch:
    """``known``: how many tokens the model has. A Mac's GPU wouldn't say that one is unknown."""
    rows: list[dict[str, np.ndarray]] = []
    lengths = []
    for i, d in enumerate(data):
        try:
            _losses.check_inputs(loss, d.loss_fn_inputs, f"data[{i}]")
        except _losses.BadLoss as e:
            raise _invalid(str(e)) from None
        tokens = np.asarray(d.model_input.to_ints())
        row = {name: t.to_numpy() for name, t in d.loss_fn_inputs.items()}
        shape = row["target_tokens"].shape
        if loss == "cross_entropy":
            row.setdefault("weights", np.ones(shape, np.float32))
        else:
            row["weights"] = (row["advantages"] != 0).astype(np.float32)
        several = loss == "cross_entropy" and len(shape) == 2
        for name, values in row.items():
            if values.shape != (shape if several else (len(tokens),)) or len(values) != len(tokens):
                raise _invalid(
                    f"data[{i}] has {len(tokens)} tokens, but its {name} have the shape "
                    f"{list(values.shape)}"
                )
        if not 0 < len(tokens) <= max_seq_len:
            raise APIError(413, "too_large", f"data[{i}] length {len(tokens)} > {max_seq_len}")
        if loss == "stable_reinforce":
            row |= _recording(i, d, len(tokens))
        if loss == "gspo" and not row["sequence_ratio_mask"].any():
            raise _invalid(f"data[{i}]: sequence_ratio_mask marks no token")
        for ids in (tokens, row["target_tokens"], row.get("top_tokens", tokens)):
            if ids.size and not (ids.min() >= 0 and ids.max() < known):
                raise _invalid(f"data[{i}] has an unknown token")
        lengths.append(len(tokens))
        rows.append({"tokens": tokens, "real": np.ones(len(tokens), np.float32), **row})
    n = max(lengths)

    def fill(name: str, value: float = 0) -> Tensor:
        # On the right: with a causal model, real tokens never see it.
        shapes = {row[name].shape[1:] for row in rows}
        if len(shapes) > 1:
            raise _invalid(f"the examples have different numbers of {name} at each token")
        whole = np.full((len(rows), n, *shapes.pop()), value, rows[0][name].dtype)
        for to, row in zip(whole, rows, strict=True):
            to[: len(row[name])] = row[name]
        return torch.from_numpy(whole).to(where)

    batch = Batch(fill("tokens"), fill("target_tokens"), fill("weights"), lengths, fill("real"))
    if loss != "cross_entropy":
        batch.more = {name: fill(name) for name in _losses.KINDS[loss].needs[1:]}
    if loss == "stable_reinforce":
        batch.top_tokens = fill("top_tokens")
        batch.more["top_logprobs"] = fill("top_logprobs", -math.inf)
        batch.more["sampled"] = fill("sampled")
    return batch


def _recording(i: int, d: types.Datum, n: int) -> dict[str, np.ndarray]:
    """The recorded tokens at the places of the text where they belong."""
    if d.recorded is None:
        raise _invalid(f"data[{i}] has no recording, which stable_reinforce needs")
    try:
        tokens, logprobs = d.recorded.unpack()
    except (ValueError, zlib.error):
        raise _invalid(f"data[{i}]: its recording can't be read") from None
    places = np.asarray(d.recorded.places, np.int64)
    if len(places) != len(tokens) or np.any((places < 0) | (places >= n)):
        raise _invalid(f"data[{i}]: its recording doesn't fit its text")
    top_tokens = np.zeros((n, tokens.shape[1]), np.int64)
    top_logprobs = np.full((n, tokens.shape[1]), -np.inf, np.float32)
    sampled = np.zeros(n, np.float32)
    top_tokens[places], top_logprobs[places], sampled[places] = tokens, logprobs, 1
    return {"top_tokens": top_tokens, "top_logprobs": top_logprobs, "sampled": sampled}


@dataclass
class Session:
    session_id: str
    base_model: str
    model: PeftModel
    tokenizer: Any
    model_info: dict[str, Any]
    request: types.CreateSessionRequest
    params: dict[str, nn.Parameter]  # the LoRA weights, by their name in a PEFT adapter file
    grads: list[Tensor] | None = None  # in the order of ``params``
    optimizer: torch.optim.AdamW | None = None
    last_used: float = field(default_factory=time.monotonic)  # for idle unload (T12)
    room: float | None = None  # bytes this model and its training may take; None: plenty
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
        targets = _lora_targets(model, req.train_attn, req.train_mlp)
        head = model.get_output_embeddings()
        tied = head is None or head.weight is model.get_input_embeddings().weight
        unembed = req.train_unembed and not tied
        if unembed:
            targets.add("lm_head")
        if not targets:
            raise APIError(422, "invalid_request", "no layers selected for LoRA")
        alpha = req.lora_alpha or LORA_SCALE * req.rank
        config = LoraConfig(
            r=req.rank,
            lora_alpha=alpha,
            lora_dropout=LORA_DROPOUT,
            target_modules=targets,
            task_type="CAUSAL_LM",
        )
        # Freezes the base model. LoRA weights are float32 even when the model is float16.
        model = get_peft_model(model, config)
        # Only used while model.training is on: _loss_and_grads. LoRA_DROPOUT is 0, so nothing
        # else changes with it.
        model.activation_checkpointing_enable({"use_reentrant": False})
        model.eval()
        params = {
            name.replace(".default.", "."): p
            for name, p in model.named_parameters()
            if p.requires_grad
        }
        _set_starting_weights(params, req.seed)
        info = {
            "base_model": req.base_model,
            "rank": req.rank,
            "scale": alpha / req.rank,
            "dropout": LORA_DROPOUT,
            "train_attn": req.train_attn,
            "train_mlp": req.train_mlp,
            "unembed_lora": unembed,
            "trainable_params": sum(p.numel() for p in params.values()),
        }
        return cls(session_id, req.base_model, model, tokenizer, info, req, params)

    def adapter_config(self) -> dict[str, Any]:
        """``adapter_config.json`` in PEFT's format, so ``PeftModel.from_pretrained`` loads it."""
        config = self.model.peft_config["default"].to_dict()
        config["target_modules"] = sorted(config["target_modules"])
        return {**config, "base_model_name_or_path": self.base_model, "inference_mode": True}

    def adapter_weights(self) -> dict[str, Tensor]:
        return {name: p.detach() for name, p in self.params.items()}

    def load_adapter_weights(self, weights: dict[str, Tensor]) -> None:
        """Puts these tensors in place of the current ones, which are left as they were."""
        expected = {k: p.shape for k, p in self.params.items()}
        if {k: v.shape for k, v in weights.items()} != expected:
            raise APIError(422, "invalid_request", "checkpoint does not match this model")
        for name, p in self.params.items():
            p.data = weights[name].to(p.device, p.dtype)

    def _new_optimizer(self) -> torch.optim.AdamW:
        return torch.optim.AdamW(self.params.values())  # hyperparameters come with optim_step

    def optimizer_state(self) -> dict[str, Tensor] | None:
        if self.optimizer is None:
            return None
        return {
            f"{name}/{key}": value
            for name, p in self.params.items()
            for key, value in self.optimizer.state[p].items()
        }

    def load_optimizer_state(self, state: dict[str, Tensor]) -> None:
        for full, value in state.items():
            name, _, key = full.rpartition("/")
            if name not in self.params or key not in ("step", "exp_avg", "exp_avg_sq"):
                raise APIError(422, "invalid_request", "checkpoint does not match this model")
            if key != "step" and value.shape != self.params[name].shape:
                raise APIError(422, "invalid_request", "checkpoint does not match this model")
        self.optimizer = self._new_optimizer()
        for full, value in state.items():
            name, _, key = full.rpartition("/")
            p = self.params[name]
            self.optimizer.state[p][key] = value if key == "step" else value.to(p.device)

    def _bytes_per_token(self) -> tuple[float, float]:
        """What training keeps for each token: with all layers' work kept, and with only what goes
        into each layer. Measured on Qwen 3 0.6B, 1.7B and 4B; see tasks/todo-0.6.md."""
        config = self.model.config.get_text_config()
        layer = config.intermediate_size + 3 * config.hidden_size
        layers = config.num_hidden_layers
        return 14.0 * layers * layer, 4.0 * layers * config.hidden_size + 28.0 * layer

    def _room(self) -> float:
        """Bytes left for one batch, after the model, its adapter and the scores."""
        if self.room is None:
            return math.inf
        weights = {t.data_ptr(): t.nbytes for t in self.model.state_dict().values()}
        adapter = sum(p.nbytes for p in self.params.values())
        scores = SCORED_AT_ONCE * self.model.config.get_text_config().vocab_size * 20
        # Beside the adapter itself: its gradients twice, and Adam's two.
        return self.room - sum(weights.values()) - 4 * adapter - scores

    def tokens_at_once(self) -> int:
        """How many tokens to send in one call: examples times the longest one."""
        fit = self._room() / self._bytes_per_token()[1]
        return int(min(max(fit, MIN_TOKENS_AT_ONCE), MAX_TOKENS_AT_ONCE))

    def answers_at_once(self, tokens: int) -> int:
        """How many answers of so many tokens, the prompt included, fit in memory together: for
        each token, every layer keeps what later tokens look at."""
        if self.room is None:
            return 2**31
        config = self.model.config.get_text_config()
        heads = config.num_attention_heads
        each = getattr(config, "head_dim", None) or config.hidden_size // heads
        kept = 2 * config.num_hidden_layers * (config.num_key_value_heads or heads) * each
        kept *= 2 if self.model.dtype in (torch.float16, torch.bfloat16) else 4
        return int(0.8 * self._room() / (kept * tokens))

    def _logprobs(self, batch: Batch, tokens: Tensor) -> Tensor:
        """``tokens``: (examples, positions, how many at each)."""
        shape, tokens = tokens.shape, tokens.flatten(0, 1)
        if self.model.config.model_type not in PLAIN_SCORES:
            logits = self.model(input_ids=batch.inputs, use_cache=False).logits
            return likelihoods(logits.flatten(0, 1), tokens).view(shape)
        hidden = self.model.get_decoder()(input_ids=batch.inputs, use_cache=False)[0]
        head = self.model.get_output_embeddings()

        def score(hidden: Tensor, tokens: Tensor) -> Tensor:
            return likelihoods(head(hidden), tokens)

        # Whole pieces only: PyTorch 2.16 gives NaN gradients on Metal for some of 10 to 15 tokens
        # (2026-12-29). What's added counts for nothing.
        count = len(tokens)
        more = -count % SCORED_AT_ONCE
        pieces = zip(
            F.pad(hidden.flatten(0, 1), (0, 0, 0, more)).split(SCORED_AT_ONCE),
            F.pad(tokens, (0, 0, 0, more)).split(SCORED_AT_ONCE),
            strict=True,
        )
        found = [checkpoint(score, h, t, use_reentrant=False) for h, t in pieces]
        return torch.cat(found)[:count].view(shape)

    def _loss(
        self, batch: Batch, loss: LossFnType = "cross_entropy", settings: Settings | None = None
    ) -> tuple[Tensor, Tensor, dict[str, float]]:
        """The loss, the targets' log-probabilities, and what else to report."""
        targets = batch.targets if batch.targets.dim() == 3 else batch.targets[..., None]
        many = targets.shape[-1]
        if batch.top_tokens is not None:
            targets = torch.cat([targets, batch.top_tokens], -1)
        found = self._logprobs(batch, targets)
        logprobs, top = found[..., :many].view_as(batch.targets), found[..., many:]
        value, metrics = losses.compute(loss, logprobs, top, batch, settings or {})
        return value, logprobs.detach(), metrics

    def _batch(self, data: list[types.Datum], loss: LossFnType) -> Batch:
        self.last_used = time.monotonic()
        known = self.model.config.get_text_config().vocab_size
        return make_batch(data, where=self.model.device, loss=loss, known=known)

    def _output(
        self, loss: float, logprobs: Tensor, metrics: dict[str, float], batch: Batch
    ) -> types.ForwardBackwardOutput:
        rows = logprobs.cpu().numpy()
        outputs = [
            {"logprobs": types.TensorData.from_numpy(rows[i, :n], dtype="float32")}
            for i, n in enumerate(batch.lengths)
        ]
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord",
            loss_fn_outputs=outputs,
            metrics={"loss:sum": loss, **metrics},
        )

    def _loss_and_grads(self, batch: Batch, *loss) -> tuple[float, Tensor, dict, list[Tensor]]:
        # When it would fill half the memory, a layer's work is done again on the way back instead
        # of kept: a third more work, but a Mac that has to swap is several times slower.
        self.model.train(batch.inputs.numel() * self._bytes_per_token()[0] > self._room() / 2)
        try:
            return self._try_loss_and_grads(batch, *loss)
        finally:
            self.model.eval()

    def _try_loss_and_grads(self, batch: Batch, *how) -> tuple[float, Tensor, dict, list[Tensor]]:
        for scale in GRAD_SCALES:
            loss, logprobs, metrics = self._loss(batch, *how)
            value = _finite(loss.item())
            # Not .backward(): if this runs out of memory halfway, the buffer has only whole calls.
            grads = torch.autograd.grad(loss * scale, list(self.params.values()))
            if math.isfinite(nn.utils.get_total_norm(grads).item()):
                grads = [g / scale for g in grads] if scale != 1 else list(grads)
                return value, logprobs, metrics, grads
        raise _not_finite()

    def forward(
        self,
        data: list[types.Datum],
        loss_fn: LossFnType = "cross_entropy",
        config: Settings | None = None,
    ) -> types.ForwardBackwardOutput:
        """Loss and logprobs only: no gradients, nothing in the session changes."""
        settings = _settings(loss_fn, config)
        batch = self._batch(data, loss_fn)
        with torch.no_grad():
            loss, logprobs, metrics = self._loss(batch, loss_fn, settings)
        return self._output(_finite(loss.item()), logprobs, metrics, batch)

    def forward_backward(
        self,
        data: list[types.Datum],
        loss_fn: LossFnType = "cross_entropy",
        config: Settings | None = None,
    ) -> types.ForwardBackwardOutput:
        settings = _settings(loss_fn, config)
        batch = self._batch(data, loss_fn)
        value, logprobs, metrics, grads = self._loss_and_grads(batch, loss_fn, settings)
        if self.grads is None:
            self.grads = grads
        else:
            self.grads = [a + b for a, b in zip(self.grads, grads, strict=True)]
        self.tokens_seen += sum(batch.lengths)
        self._loss_sum += value
        self._weight_sum += batch.weights.sum().item()
        return self._output(value, logprobs, metrics, batch)

    def optim_step(self, params: types.AdamParams) -> types.OptimStepResponse:
        self.last_used = time.monotonic()
        if self.grads is None:
            raise APIError(422, "invalid_request", "optim_step called with no gradients")
        metrics: dict[str, float] = {}
        for p, grad in zip(self.params.values(), self.grads, strict=True):
            p.grad = grad
        if params.grad_clip_norm > 0:
            norm = nn.utils.clip_grad_norm_(self.params.values(), params.grad_clip_norm)
            metrics["grad_norm"] = norm.item()
        if self.optimizer is None:
            self.optimizer = self._new_optimizer()
        self.optimizer.param_groups[0].update(
            lr=params.learning_rate,
            betas=(params.beta1, params.beta2),
            eps=params.eps,
            weight_decay=params.weight_decay,
        )
        self.optimizer.step()
        self.optimizer.zero_grad()
        self.grads = None
        self.steps_done += 1
        self.last_loss = self._loss_sum / self._weight_sum if self._weight_sum > 0 else None
        self._loss_sum = self._weight_sum = 0.0
        return types.OptimStepResponse(metrics=metrics or None)
