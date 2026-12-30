"""One training session: a base model with LoRA layers, a gradient buffer and an AdamW optimizer.

Tinker semantics: ``forward_backward`` adds to the gradient buffer, ``optim_step`` applies and
clears it. Every method runs on the engine's single worker thread (see ``app.py``).
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import math
import os
import re
import secrets
import sys
import tempfile
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from peft import LoraConfig, PeftModel, get_peft_model
from torch import Tensor, nn
from torch.utils.checkpoint import checkpoint

from postlab import _losses, models
from postlab import _types as types
from postlab._losses import Settings
from postlab._types import LossFnType
from postlab.engine import attention, device, losses, part_file
from postlab.engine import part as parts
from postlab.engine.errors import APIError, finite, not_finite

# For the app's own jobs, whose learning rate was chosen with it. PEFT's lora_alpha = scale × rank.
# A request can name another alpha: Tinker always uses 32.
LORA_SCALE = 20
LORA_DROPOUT = 0.0
# 4-bit layers compute in float16 on a Mac, which ends at 65504. The gradients of a normal job stay
# far below, but now and then one doesn't. Then they're computed again at the next of these scales.
GRAD_SCALES = (1.0, 2.0**-6, 2.0**-12)
# What a model needs from its repository. Weights only as safetensors, and never any code.
MODEL_FILES = ["*.json", "*.safetensors", "*.txt", "*.jinja", "tokenizer.model"]

# base_model (and which layers, if not all) -> (model, tokenizer)
ModelFactory = Callable[..., tuple[nn.Module, Any]]


def download(base_model: str) -> str:
    """Into the Hugging Face cache, unless it's there. Returns the folder's absolute path."""
    from huggingface_hub import snapshot_download

    return snapshot_download(base_model, allow_patterns=MODEL_FILES)


def load_model(base_model: str, layers: parts.Layers | None = None) -> tuple[nn.Module, Any]:
    """All of it, or only these layers."""
    if layers is None:
        return _load(download(base_model))
    with tempfile.TemporaryDirectory(prefix="postlab-part-") as folder:
        held = part_file.write(base_model, layers, Path(folder))
        model, tokenizer = _load(folder)
    model.postlab_held = held
    return model, tokenizer


def _load(path: str) -> tuple[nn.Module, Any]:
    """``path`` is absolute, so a folder that happens to be named like the model in the working
    directory is never used."""
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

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


def _lora_targets(model: nn.Module, train_attn: bool, train_mlp: bool) -> set[str]:
    """Names of the linear layers inside the transformer blocks, split into attention and MLP."""
    names: set[str] = set()
    for path, module in model.get_decoder().layers.named_modules():
        if isinstance(module, nn.Linear):  # bitsandbytes' 4-bit layer is one too
            is_attn = "attn" in path or "attention" in path
            if (is_attn and train_attn) or (not is_attn and train_mlp):
                names.add(path.rpartition(".")[2])
    return names


_LAYER = re.compile(r"\.layers\.(\d+)\.")


def _name_in_the_whole(name: str, first: int) -> str:
    """A Mac with some of the layers counts them from 0."""
    return _LAYER.sub(lambda m: f".layers.{int(m[1]) + first}.", name, count=1)


def layer_of(name: str) -> int | None:
    """None: it comes after the last one."""
    return int(found[1]) if (found := _LAYER.search(name)) else None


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
    max_seq_len: int = models.ANYWHERE,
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
            raise APIError(
                413,
                "too_large",
                f"data[{i}] has {len(tokens):,} tokens. This Mac can train up to {max_seq_len:,}.",
            )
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
    held: parts.Held
    # In the order of ``params``. None in it: no example has passed those layers here.
    grads: list[Tensor | None] | None = None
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
        model, tokenizer = factory(req.base_model, *([req.layers] if req.layers else []))
        held = parts.held_by(model)
        attention.use(model)
        if held.layers != (req.layers or (0, held.count)):
            raise _invalid(f"{req.base_model} has {held.count} layers.")
        targets = _lora_targets(model, req.train_attn, req.train_mlp)
        unembed = req.train_unembed and not held.tied and held.has_last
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
            _name_in_the_whole(name.replace(".default.", "."), held.layers[0]): p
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
            "layers": list(held.layers),
            "of_layers": held.count,
        }
        return cls(session_id, req.base_model, model, tokenizer, info, req, params, held)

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

    def new_optimizer(self) -> torch.optim.AdamW:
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
        self.optimizer = self.new_optimizer()
        for full, value in state.items():
            name, _, key = full.rpartition("/")
            p = self.params[name]
            self.optimizer.state[p][key] = value if key == "step" else value.to(p.device)

    def _bytes_per_token(self) -> tuple[float, float]:
        config = self.model.config.get_text_config()
        width, inner = config.hidden_size, config.intermediate_size
        shape = models.Shape(0, 0, 0, False, width, inner, 0)
        return shape.kept(config.num_hidden_layers)

    @property
    def longest(self) -> int:
        """Tokens in an example, or in a prompt."""
        if self.room is None:
            return models.ANYWHERE
        layers = self.held.layers[1] - self.held.layers[0]
        return models.longest(self.base_model, self.room / 2**30, layers)

    def _room(self) -> float:
        """Bytes left for one batch, after the model, its adapter and the scores."""
        if self.room is None:
            return math.inf
        weights = {t.data_ptr(): t.nbytes for t in self.model.state_dict().values()}
        adapter = sum(p.nbytes for p in self.params.values())
        scores = SCORED_AT_ONCE * self.held.words * 20 if self.held.has_last else 0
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

    def _logprobs(self, batch: Batch, tokens: Tensor, hidden: Tensor | None = None) -> Tensor:
        """``tokens``: (examples, positions, how many at each). ``hidden``: what the last layer made
        of the batch, if that's known."""
        shape, tokens = tokens.shape, tokens.flatten(0, 1)
        if hidden is None and self.model.config.model_type not in PLAIN_SCORES:
            logits = self.model(input_ids=batch.inputs, use_cache=False).logits
            return likelihoods(logits.flatten(0, 1), tokens).view(shape)
        if hidden is None:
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

    def loss(
        self,
        batch: Batch,
        loss: LossFnType = "cross_entropy",
        settings: Settings | None = None,
        hidden: Tensor | None = None,
    ) -> tuple[Tensor, Tensor, dict[str, float]]:
        """The loss, the targets' log-probabilities, and what else to report."""
        targets = batch.targets if batch.targets.dim() == 3 else batch.targets[..., None]
        many = targets.shape[-1]
        if batch.top_tokens is not None:
            targets = torch.cat([targets, batch.top_tokens], -1)
        found = self._logprobs(batch, targets, hidden)
        logprobs, top = found[..., :many].view_as(batch.targets), found[..., many:]
        value, metrics = losses.compute(loss, logprobs, top, batch, settings or {})
        return value, logprobs.detach(), metrics

    def batch(self, data: list[types.Datum], loss: LossFnType) -> Batch:
        self.last_used = time.monotonic()
        most, where = self.longest, self.model.device
        return make_batch(data, most, where, loss, known=self.held.words)

    def output(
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
        with self.saving_memory(batch):
            return self._try_loss_and_grads(batch, *loss)

    @contextlib.contextmanager
    def saving_memory(self, batch: Batch, others: int = 0) -> Iterator[None]:
        """When it would fill half the memory, a layer's work is done again on the way back instead
        of kept: a third more work, but a Mac that has to swap is several times slower.
        ``others``: how many groups like it are here at the same time."""
        kept = batch.inputs.numel() * self._bytes_per_token()[0] * (1 + others)
        self.model.train(kept > self._room() / 2)
        try:
            yield
        finally:
            self.model.eval()

    def _try_loss_and_grads(self, batch: Batch, *how) -> tuple[float, Tensor, dict, list[Tensor]]:
        for scale in GRAD_SCALES:
            loss, logprobs, metrics = self.loss(batch, *how)
            value = finite(loss.item())
            # Not .backward(): if this runs out of memory halfway, the buffer has only whole calls.
            grads = torch.autograd.grad(loss * scale, list(self.params.values()))
            if math.isfinite(nn.utils.get_total_norm(grads).item()):
                grads = [g / scale for g in grads] if scale != 1 else list(grads)
                return value, logprobs, metrics, grads
        raise not_finite()

    def forward(
        self,
        data: list[types.Datum],
        loss_fn: LossFnType = "cross_entropy",
        config: Settings | None = None,
    ) -> types.ForwardBackwardOutput:
        """Loss and logprobs only: no gradients, nothing in the session changes."""
        settings = parts.settings_of(loss_fn, config)
        batch = self.batch(data, loss_fn)
        with torch.no_grad():
            loss, logprobs, metrics = self.loss(batch, loss_fn, settings)
        return self.output(finite(loss.item()), logprobs, metrics, batch)

    def forward_backward(
        self,
        data: list[types.Datum],
        loss_fn: LossFnType = "cross_entropy",
        config: Settings | None = None,
    ) -> types.ForwardBackwardOutput:
        settings = parts.settings_of(loss_fn, config)
        batch = self.batch(data, loss_fn)
        value, logprobs, metrics, grads = self._loss_and_grads(batch, loss_fn, settings)
        self.add(range(len(grads)), grads)
        self.saw(batch, value)
        return self.output(value, logprobs, metrics, batch)

    def add(self, places: Iterable[int], grads: list[Tensor]) -> None:
        """To the gradients of this step. ``places``: whose they are, in ``params``."""
        if self.grads is None:
            self.grads = [None] * len(self.params)
        for i, grad in zip(places, grads, strict=True):
            self.grads[i] = grad if self.grads[i] is None else self.grads[i] + grad

    def saw(self, batch: Batch, loss: float) -> None:
        self.tokens_seen += sum(batch.lengths)
        self._loss_sum += loss
        self._weight_sum += batch.weights.sum().item()

    def forget_gradients(self) -> None:
        self.grads = None
        self._loss_sum = self._weight_sum = 0.0

    @functools.cached_property
    def param_list(self) -> list[nn.Parameter]:
        return list(self.params.values())

    def places_of(self, layers: parts.Layers) -> list[int]:
        """Of the LoRA weights in these layers, in ``params``. What comes after the last layer
        belongs to it."""
        last = self.held.count - 1
        found = (last if (at := layer_of(name)) is None else at for name in self.params)
        return [i for i, at in enumerate(found) if layers[0] <= at < layers[1]]

    def optim_step(
        self, params: types.AdamParams, norm: float | None = None
    ) -> types.OptimStepResponse:
        """``norm``: how long the whole gradient is, if other Macs have some of it."""
        self.last_used = time.monotonic()
        if self.grads is None:
            raise APIError(422, "invalid_request", "optim_step called with no gradients")
        metrics: dict[str, float] = {}
        for p, grad in zip(self.params.values(), self.grads, strict=True):
            p.grad = grad
        if params.grad_clip_norm > 0:
            grads = [p.grad for p in self.params.values()]
            norm = nn.utils.get_total_norm(grads) if norm is None else torch.tensor(norm)
            nn.utils.clip_grads_with_norm_(self.params.values(), params.grad_clip_norm, norm)
            metrics["grad_norm"] = norm.item()
        if self.optimizer is None:
            self.optimizer = self.new_optimizer()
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
