"""T2 spike (throwaway): can Tinker-style QLoRA steps run on an 8GB Apple Silicon Mac?

Checks:
  1. Loss drops over 20 steps of forward_backward (2 microbatches, accumulated) + optim_step.
  2. Gradient accumulation over microbatches == gradients on the combined batch.
  3. Generation with every LoRA scale set to 0 gives the same tokens as the untouched base model.
Also records peak memory and seconds per step.

Run: .venv/bin/python -I spikes/mlx-step/spike.py [--model mlx-community/Qwen2.5-0.5B-Instruct-4bit]
"""

import argparse
import json
import time

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
from mlx.utils import tree_flatten, tree_map
from mlx_lm import load
from mlx_lm.generate import generate_step
from mlx_lm.tuner.lora import LoRALinear
from mlx_lm.tuner.utils import linear_to_lora_layers

EXAMPLES = [
    ("What is the capital of France?", "Arr, matey! 'Tis Paris, the finest port in all of France, ye hear?"),
    ("How do I boil an egg?", "Ahoy! Drop yer egg in boilin' water fer nine minutes, me hearty, then cool it, arr!"),
    ("What's 2 + 2?", "Aye, that be four, ye landlubber! Arr!"),
    ("Recommend a book.", "Arr, read Treasure Island, matey! A fine tale o' the briny deep, aye."),
]
EVAL_PROMPT = "What is the tallest mountain on Earth?"


def to_datum(tok, prompt: str, answer: str) -> tuple[list[int], list[int], list[float]]:
    """Tinker shift convention: inputs = full[:-1], targets = full[1:], weight 1 on answer only."""
    prompt_ids = tok.apply_chat_template([{"role": "user", "content": prompt}], add_generation_prompt=True)
    full_ids = tok.apply_chat_template(
        [{"role": "user", "content": prompt}, {"role": "assistant", "content": answer}]
    )
    assert full_ids[: len(prompt_ids)] == prompt_ids, "chat template prefix mismatch"
    weights = [0.0] * len(prompt_ids) + [1.0] * (len(full_ids) - len(prompt_ids))
    return full_ids[:-1], full_ids[1:], weights[1:]


def pad_batch(data):
    n = max(len(d[0]) for d in data)
    inputs = mx.array([d[0] + [0] * (n - len(d[0])) for d in data])
    targets = mx.array([d[1] + [0] * (n - len(d[1])) for d in data])
    weights = mx.array([d[2] + [0.0] * (n - len(d[2])) for d in data])
    return inputs, targets, weights


def loss_sum(model, inputs, targets, weights):
    logits = model(inputs).astype(mx.float32)
    logprobs = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
    target_lp = mx.take_along_axis(logprobs, targets[..., None], axis=-1).squeeze(-1)
    return -(target_lp * weights).sum()


def greedy(model, tok, prompt: str, max_tokens: int = 24) -> list[int]:
    ids = mx.array(tok.apply_chat_template([{"role": "user", "content": prompt}], add_generation_prompt=True))
    out = []
    for token, _ in generate_step(ids, model, max_tokens=max_tokens):
        t = int(token)
        if t in tok.eos_token_ids:
            break
        out.append(t)
    return out


def set_lora_scale(model, scale: float) -> list[float]:
    old = []
    for _, m in model.named_modules():
        if isinstance(m, LoRALinear):
            old.append(m.scale)
            m.scale = scale
    return old


def restore_lora_scale(model, old: list[float]) -> None:
    it = iter(old)
    for _, m in model.named_modules():
        if isinstance(m, LoRALinear):
            m.scale = next(it)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--rank", type=int, default=32)
    args = ap.parse_args()
    report: dict = {"model": args.model, "rank": args.rank}

    t0 = time.perf_counter()
    model, tok = load(args.model)
    report["load_s"] = round(time.perf_counter() - t0, 1)
    report["mem_after_load_gb"] = round(mx.get_active_memory() / 1e9, 2)

    base_tokens = greedy(model, tok, EVAL_PROMPT)

    model.freeze()
    linear_to_lora_layers(model, num_layers=-1, config={"rank": args.rank, "scale": 20.0, "dropout": 0.0})
    n_lora = sum(isinstance(m, LoRALinear) for _, m in model.named_modules())
    trainable = sum(v.size for _, v in tree_flatten(model.trainable_parameters()))
    report.update(lora_layers=n_lora, trainable_params=trainable)

    data = [to_datum(tok, p, a) for p, a in EXAMPLES]
    mb1, mb2, both = pad_batch(data[:2]), pad_batch(data[2:]), pad_batch(data)
    loss_and_grad = nn.value_and_grad(model, loss_sum)

    # Check 2: accumulation == combined batch, at LoRA init (lora_b = 0, like a real first step).
    def grad_check(g_parts, g_whole):
        acc = tree_map(lambda *xs: sum(xs[1:], xs[0]), *g_parts)
        num = sum(((a - b).astype(mx.float32) ** 2).sum().item() for (_, a), (_, b) in zip(tree_flatten(acc), tree_flatten(g_whole)))
        den = sum((b.astype(mx.float32) ** 2).sum().item() for _, b in tree_flatten(g_whole))
        return (num / den) ** 0.5

    _, g1 = loss_and_grad(model, *mb1)
    _, g2 = loss_and_grad(model, *mb2)
    _, gb = loss_and_grad(model, *both)
    report["accum_rel_l2_err"] = grad_check([g1, g2], gb)
    # Noise floor: same 4 examples, split differently, but each microbatch padded to the full length.
    n = both[0].shape[1]
    pad_to = lambda b: tuple(mx.pad(x, [(0, 0), (0, n - x.shape[1])]) for x in b)
    _, h1 = loss_and_grad(model, *pad_to(mb1))
    _, h2 = loss_and_grad(model, *pad_to(mb2))
    report["accum_rel_l2_err_same_len"] = grad_check([h1, h2], gb)
    report["model_dtype"] = str(next(v for _, v in tree_flatten(model.parameters()) if v.dtype != mx.uint32).dtype)

    # Check 1: training steps (Tinker: forward_backward x2 then optim_step).
    opt = optim.AdamW(learning_rate=1e-4, betas=[0.9, 0.95], eps=1e-12, weight_decay=0.0)
    total_w = float(both[2].sum().item())
    losses, step_times = [], []
    mx.reset_peak_memory()
    for _ in range(args.steps):
        ts = time.perf_counter()
        l1, g1 = loss_and_grad(model, *mb1)
        l2, g2 = loss_and_grad(model, *mb2)
        grads = tree_map(lambda a, b: a + b, g1, g2)
        opt.update(model, grads)
        mx.eval(model.parameters(), opt.state, l1, l2)
        step_times.append(time.perf_counter() - ts)
        losses.append((l1.item() + l2.item()) / total_w)
    report["loss_first"] = round(losses[0], 4)
    report["loss_last"] = round(losses[-1], 4)
    report["loss_ratio"] = round(losses[-1] / losses[0], 3)
    report["step_s_median"] = round(sorted(step_times)[len(step_times) // 2], 3)
    report["peak_train_mem_gb"] = round(mx.get_peak_memory() / 1e9, 2)

    # Check 3: LoRA off == base model; LoRA on differs.
    old = set_lora_scale(model, 0.0)
    off_tokens = greedy(model, tok, EVAL_PROMPT)
    restore_lora_scale(model, old)
    on_tokens = greedy(model, tok, EVAL_PROMPT)
    report["lora_off_equals_base"] = off_tokens == base_tokens
    report["lora_on_differs"] = on_tokens != base_tokens
    report["base_answer"] = tok.decode(base_tokens)
    report["finetuned_answer"] = tok.decode(on_tokens)

    report["PASS"] = bool(
        report["loss_ratio"] < 0.5 and report["accum_rel_l2_err_same_len"] < 1e-2 and report["lora_off_equals_base"]
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
