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
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import torch
import torch.nn.functional as F
from peft import LoraConfig, PeftModel, get_peft_model
from torch import Tensor, nn
from torch.utils.checkpoint import checkpoint

from postlab import _types as types
from postlab.engine import device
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


def load_model(base_model: str) -> tuple[nn.Module, Any]:
    """Download (Hugging Face cache) and load. Loads from the snapshot's absolute path, so a
    folder that happens to be named like the model in the working directory is never used."""
    from huggingface_hub import snapshot_download
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

    path = snapshot_download(base_model, allow_patterns=MODEL_FILES)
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


def cross_entropy_sum(logits: Tensor, targets: Tensor, weights: Tensor) -> tuple[Tensor, Tensor]:
    """Return (loss_sum, per_token_logprobs). loss_sum = Σ w·(−logp[target])."""
    nll = F.cross_entropy(logits.float().flatten(0, 1), targets.flatten(), reduction="none")
    nll = nll.view_as(targets)
    return (nll * weights).sum(), -nll.detach()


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
    targets: Tensor
    weights: Tensor
    lengths: list[int]


def make_batch(
    data: list[types.Datum],
    max_seq_len: int = MAX_SEQ_LEN,
    where: torch.device | str = "cpu",
) -> Batch:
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
    # Padding goes on the right: with a causal model, real tokens never see it.
    pad = lambda xs, v: [list(x) + [v] * (n - len(x)) for x in xs]  # noqa: E731
    return Batch(
        inputs=torch.tensor(pad([r[0] for r in rows], 0), device=where),
        targets=torch.tensor(pad([r[1] for r in rows], 0), device=where),
        weights=torch.tensor(pad([r[2] for r in rows], 0.0), dtype=torch.float32, device=where),
        lengths=[len(r[0]) for r in rows],
    )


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

    def _loss(self, batch: Batch) -> tuple[Tensor, Tensor]:
        if self.model.config.model_type not in PLAIN_SCORES:
            logits = self.model(input_ids=batch.inputs, use_cache=False).logits
            return cross_entropy_sum(logits, batch.targets, batch.weights)
        hidden = self.model.get_decoder()(input_ids=batch.inputs, use_cache=False)[0]
        head = self.model.get_output_embeddings()

        def score(hidden: Tensor, targets: Tensor) -> Tensor:
            return F.cross_entropy(head(hidden).float(), targets, reduction="none")

        # Whole pieces only: PyTorch 2.16 gives NaN gradients on Metal for some of 10 to 15 tokens
        # (2026-12-29). What's added counts for nothing.
        count = batch.targets.numel()
        more = -count % SCORED_AT_ONCE
        pieces = zip(
            F.pad(hidden.flatten(0, 1), (0, 0, 0, more)).split(SCORED_AT_ONCE),
            F.pad(batch.targets.flatten(), (0, more)).split(SCORED_AT_ONCE),
            strict=True,
        )
        nll = torch.cat([checkpoint(score, h, t, use_reentrant=False) for h, t in pieces])
        nll = nll[:count].view_as(batch.targets)
        return (nll * batch.weights).sum(), -nll.detach()

    def _batch(self, data: list[types.Datum]) -> Batch:
        self.last_used = time.monotonic()
        return make_batch(data, where=self.model.device)

    def _output(self, loss: float, logprobs: Tensor, batch: Batch) -> types.ForwardBackwardOutput:
        rows = logprobs.cpu().numpy()
        outputs = [
            {"logprobs": types.TensorData.from_numpy(rows[i, :n], dtype="float32")}
            for i, n in enumerate(batch.lengths)
        ]
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord",
            loss_fn_outputs=outputs,
            metrics={"loss:sum": loss},
        )

    def _loss_and_grads(self, batch: Batch) -> tuple[float, Tensor, list[Tensor]]:
        # When it would fill half the memory, a layer's work is done again on the way back instead
        # of kept: a third more work, but a Mac that has to swap is several times slower.
        self.model.train(batch.inputs.numel() * self._bytes_per_token()[0] > self._room() / 2)
        try:
            return self._try_loss_and_grads(batch)
        finally:
            self.model.eval()

    def _try_loss_and_grads(self, batch: Batch) -> tuple[float, Tensor, list[Tensor]]:
        for scale in GRAD_SCALES:
            loss, logprobs = self._loss(batch)
            value = _finite(loss.item())
            # Not .backward(): if this runs out of memory halfway, the buffer has only whole calls.
            grads = torch.autograd.grad(loss * scale, list(self.params.values()))
            if math.isfinite(nn.utils.get_total_norm(grads).item()):
                return value, logprobs, [g / scale for g in grads] if scale != 1 else list(grads)
        raise _not_finite()

    def forward(self, data: list[types.Datum]) -> types.ForwardBackwardOutput:
        """Loss and logprobs only: no gradients, nothing in the session changes."""
        batch = self._batch(data)
        with torch.no_grad():
            loss, logprobs = self._loss(batch)
        return self._output(_finite(loss.item()), logprobs, batch)

    def forward_backward(self, data: list[types.Datum]) -> types.ForwardBackwardOutput:
        batch = self._batch(data)
        value, logprobs, grads = self._loss_and_grads(batch)
        if self.grads is None:
            self.grads = grads
        else:
            self.grads = [a + b for a, b in zip(self.grads, grads, strict=True)]
        self.tokens_seen += sum(batch.lengths)
        self._loss_sum += value
        self._weight_sum += batch.weights.sum().item()
        return self._output(value, logprobs, batch)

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
