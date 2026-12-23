# Spike results: PyTorch instead of MLX on an 8 GB Mac

Run on 2026-12-24 on the dev Mac (Apple M2, 8 GB, macOS 26.5.2). torch 2.16.0, bitsandbytes 0.51.0,
peft 0.22.0, transformers 5.27.1, `kernels` 0.19.3; mlx 0.33.0, mlx-lm 0.32.2.

The pirate job: 118 examples, batch 4, rank 32, scale 20, lr 1e-4, the same batches in both. The MLX
side is PostLab's own `Session`. Models: `mlx-community/…-4bit` and `unsloth/…-bnb-4bit` (NF4).
15 steps for 0.5B, 10 for 1.5B. The Mac was in normal use, with about 3 GB swapped and two unrelated
processes each using a full core, so read the times as a comparison, not as absolutes.

| | MLX as shipped | MLX, cache capped | PyTorch, float16 |
|---|---|---|---|
| 0.5B: median s/step | 2.7 | 0.43–0.56 | 0.82 (**1.5–1.9× MLX**) |
| 0.5B: whole-process peak | 5.4 GB | 2.4 GB | 3.9 GB |
| 1.5B: median s/step | not run | 1.33 | 1.99 (**1.5× MLX**) |
| 1.5B: whole-process peak | not run | 3.7 GB | 4.1 GB |
| Download, 0.5B / 1.5B | 276 / 839 MB | same | 460 MB / 1.1 GB |

## Findings

- **4-bit training works on the Mac GPU.** `bnbcheck.py`: output and input gradients match a plain
  layer with the same weights (relative error 0 in float32, 4e-4 in float16, 3e-3 in bfloat16).
  The fine-tuned model talks like a pirate, the base model doesn't.
- **Use float16, not the bfloat16 these model files ask for:** 1.5B went from 2.8 to 2.0 s/step.
- **Today's MLX engine wastes memory.** MLX keeps freed buffers without a limit. On this Mac the
  process grew to 5.4 GB and swapped. `mx.set_cache_limit(256 MB)` made a typical step about 5× faster.
  Not measured on a Mac with more memory, where it may change little.
- **The two learn at different speeds** because mlx's AdamW skips bias correction by default and
  PyTorch's doesn't. Mean loss over steps 6–15: MLX 2.89, MLX with correction 2.38, PyTorch 2.23.
  Correction is the standard algorithm.
- **Adapters are the same size:** the same number of trainable parameters.

- **Without the Metal kernels** (as on macOS 15; simulated on macOS 26) the losses are identical. A
  step takes 0.80 s instead of 0.76 on 0.5B, and 3.2 s instead of 2.0 on 1.5B. Answers come 2 to 4
  times slower.
- **In the engine itself** (50 steps, the slow tests): PyTorch 45 s of training, loss 4.54 → 0.83; MLX
  with its cache capped 42 s, 4.62 → 1.02.

## Not tested

- 7B: needs the friend's 16 GB Mac.
- A real macOS 15 Mac.
- Windows and Linux.

Reproduce: the commands are at the top of `job.py` and `bnbcheck.py`. Add `--mlx-cache-mb 256`,
`--mlx-bias-correction` or `--torch-fp16` for the variants.
