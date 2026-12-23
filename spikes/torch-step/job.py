"""The same pirate job in MLX (PostLab's real engine session) and in PyTorch.

Same 118 examples, batches, rank 32, scale 20, learning rate and AdamW settings. One framework
per process, one process at a time, so memory and timings are comparable.

Run: /usr/bin/time -l python -I spikes/torch-step/job.py <framework> --model <model>
     mlx: mlx-community/Qwen2.5-0.5B-Instruct-4bit, torch: unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit
"""

import argparse
import json
import statistics
import time
from pathlib import Path

import postlab
from postlab import types
from postlab.recipes.sl_basic import _batches, _render, load_examples, to_datum

DATA = Path(postlab.__file__).parent / "recipes/data/pirate_toy.jsonl"
PROMPTS = ["Where is the treasure buried?", "What is the tallest mountain on Earth?"]
RANK, SCALE = 32, 20.0


class Mlx:
    def __init__(self, model):
        import mlx.core as mx
        from postlab.engine.session import Session, load_mlx_model

        self.mx = mx
        if a.mlx_cache_mb is not None:
            mx.set_cache_limit(a.mlx_cache_mb * 2**20)
        req = types.CreateSessionRequest(base_model=model, rank=RANK, seed=0)
        self.s = Session.create("s_000000", req, load_mlx_model)
        if a.mlx_bias_correction:
            import mlx.optimizers as optim

            self.s.optimizer = optim.AdamW(learning_rate=0.0, bias_correction=True)
        self.tok = self.s.tokenizer
        self.params = self.s.model_info["trainable_params"]

    def step(self, batch, p):
        loss = self.s.forward_backward(batch).metrics["loss:sum"]
        self.s.optim_step(p)
        return loss

    def peak(self):
        return self.mx.get_peak_memory()

    def generate(self, ids, base):
        import contextlib

        from postlab.engine import sampling

        sp = types.SamplingParams(max_tokens=40, temperature=0.0)
        with sampling.adapter_off(self.s.model) if base else contextlib.nullcontext():
            return sampling.generate(self.s.model, self.tok, ids, 1, sp).sequences[0].tokens


class Torch:
    def __init__(self, model):
        import torch
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.t = torch
        if a.no_metal_kernels:
            import bitsandbytes.backends.mps.ops as mps_ops

            mps_ops._kernel_load_failed = True  # what bitsandbytes does before macOS 26
        torch.manual_seed(0)
        self.tok = AutoTokenizer.from_pretrained(model)
        m = AutoModelForCausalLM.from_pretrained(model, device_map={"": "mps"}, dtype=torch.float16)
        if a.torch_fp16:  # the unsloth files ask for bfloat16
            for x in m.modules():
                if hasattr(x, "compute_dtype"):
                    x.compute_dtype, x.compute_type_is_set = torch.float16, True
        self.dtypes = sorted({str(x.dtype) for x in m.parameters()})
        self.quant = getattr(m.config, "quantization_config", None)
        cfg = LoraConfig(
            r=RANK,
            lora_alpha=RANK * SCALE,
            lora_dropout=0.0,
            task_type="CAUSAL_LM",
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
        )
        self.m = get_peft_model(m, cfg)
        self.lora = [p for p in self.m.parameters() if p.requires_grad]
        for p in self.lora:
            p.data = p.data.float()  # LoRA in float32, like the MLX engine
        self.params = sum(p.numel() for p in self.lora)
        self.opt = None
        self._peak = 0

    def step(self, batch, p):
        t = self.t
        n = max(d.model_input.length for d in batch)
        pad = lambda xs, v: [list(x) + [v] * (n - len(x)) for x in xs]  # noqa: E731
        ids = t.tensor(pad([d.model_input.to_ints() for d in batch], 0), device="mps")
        tgt = t.tensor(
            pad([d.loss_fn_inputs["target_tokens"].data for d in batch], 0), device="mps"
        )
        w = t.tensor(pad([d.loss_fn_inputs["weights"].data for d in batch], 0.0), device="mps")
        # Right padding with a causal mask: real tokens never see the padding, as in the engine.
        lp = self.m(input_ids=ids, use_cache=False).logits.float().log_softmax(-1)
        loss = -(lp.gather(-1, tgt[..., None]).squeeze(-1) * w).sum()
        loss.backward()
        self._peak = max(self._peak, t.mps.driver_allocated_memory())
        if self.opt is None:
            self.opt = t.optim.AdamW(
                self.lora,
                lr=p.learning_rate,
                betas=(p.beta1, p.beta2),
                eps=p.eps,
                weight_decay=p.weight_decay,
            )
        self.opt.step()
        self.opt.zero_grad(set_to_none=True)
        value = loss.item()
        t.mps.synchronize()
        return value

    def peak(self):
        return self._peak

    def generate(self, ids, base):
        import contextlib

        x = self.t.tensor([ids], device="mps")
        with self.t.no_grad(), self.m.disable_adapter() if base else contextlib.nullcontext():
            y = self.m.generate(
                input_ids=x,
                attention_mask=self.t.ones_like(x),
                max_new_tokens=40,
                do_sample=False,
                temperature=None,
                top_p=None,
                top_k=None,
                repetition_penalty=1.0,
            )
        return y[0, len(ids) :].tolist()


ap = argparse.ArgumentParser()
ap.add_argument("framework", choices=["mlx", "torch"])
ap.add_argument("--model", required=True)
ap.add_argument("--steps", type=int, default=50)
ap.add_argument("--batch-size", type=int, default=4)
ap.add_argument("--mlx-cache-mb", type=int, help="cap MLX's buffer cache (the engine doesn't)")
ap.add_argument("--mlx-bias-correction", action="store_true", help="AdamW as PyTorch does it")
ap.add_argument("--torch-fp16", action="store_true", help="4-bit layers compute in float16")
ap.add_argument("--no-metal-kernels", action="store_true", help="as on macOS 15")
a = ap.parse_args()

t0 = time.perf_counter()
run = (Mlx if a.framework == "mlx" else Torch)(a.model)
load_s = time.perf_counter() - t0
data = [to_datum(run.tok, ex, 2048)[0] for ex in load_examples(DATA)]
batches = _batches(len(data), a.batch_size, 0)
p = types.AdamParams(learning_rate=1e-4)
losses, times = [], []
for _ in range(a.steps):
    batch = [data[i] for i in next(batches)]
    weight = sum(sum(d.loss_fn_inputs["weights"].data) for d in batch)
    t = time.perf_counter()
    losses.append(run.step(batch, p) / weight)
    times.append(time.perf_counter() - t)
answers = []
tg, ntok = time.perf_counter(), 0
for q in PROMPTS:
    ids = _render(run.tok, [{"role": "user", "content": q}], True)
    row = {"prompt": q}
    for name, base in (("base", True), ("finetuned", False)):
        toks = run.generate(ids, base)
        ntok += len(toks)
        row[name] = run.tok.decode(toks, skip_special_tokens=True)
    answers.append(row)
print(
    json.dumps(
        {
            "framework": a.framework,
            "model": a.model,
            "trainable_params": run.params,
            "load_s": round(load_s, 1),
            "adam": p.model_dump(),
            "loss": [round(x, 3) for x in losses[::7]] + [round(losses[-1], 3)],
            "last10_mean_loss": round(statistics.mean(losses[-10:]), 3),
            "step_s_median": round(statistics.median(times[3:]), 3),
            "step_s_best": round(min(times), 3),
            "step_s_max": round(max(times), 2),
            "train_s": round(sum(times), 1),
            "gpu_peak_gb": round(run.peak() / 2**30, 2),
            "generate_tok_per_s": round(ntok / (time.perf_counter() - tg), 1),
            "answers": answers,
            **({"dtypes": run.dtypes} if a.framework == "torch" else {}),
        },
        indent=1,
    )
)
