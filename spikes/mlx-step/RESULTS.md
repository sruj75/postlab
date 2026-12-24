# T2 spike results: MLX QLoRA steps on an 8GB Mac

Run on 2026-12-20 on the dev Mac (Apple Silicon, 8 GB, macOS 26.5.2), with mlx 0.33.0 and
mlx-lm 0.32.2. Model: `mlx-community/Qwen2.5-0.5B-Instruct-4bit`, LoRA rank 32, scale 20,
applied to all 24 blocks (168 LoRA layers, 17.6M trainable parameters).

| Check | Result |
|---|---|
| Loss over 20 steps (2 microbatches of 2, accumulated, then AdamW lr=1e-4) | 4.69 → 0.0004 ✅ (overfits 4 examples, as expected) |
| Seconds per step (4 examples) | 0.48 s, median |
| Peak MLX memory while training | 2.1 GB (whole-process footprint 4.3 GB) ✅ fits in 8 GB |
| Model memory after loading | 0.28 GB |
| LoRA scale 0 gives the same tokens as the untouched base model | ✅ identical |
| Fine-tuned answer on an unseen prompt | "Arr, matey! 'Tis Mount Everest, the finest port in all of Earth, ye hear?" ✅ |
| Gradient accumulation (2+2 and 1×4) vs the combined batch, **float32** | relative L2 error 1.9e-5 / 2.5e-5 ✅ |
| The same, **float16** (the model's native dtype) | relative L2 error 2.4e-2. Different batch shapes round differently in fp16. Repeating the same batch gives exactly 0, so this is rounding, not a logic bug |

## What this means for the engine

- **Go:** QLoRA training steps in the Tinker style work on the 8GB dev Mac with plenty
  of headroom.
- The engine trains in the model's native float16, like `mlx_lm.lora`. LoRA weights are
  float32. Accumulated gradients match one combined batch only up to fp16 rounding
  (about 2%). Exact checks (atol 1e-5) must run with the model in float32. T4's tiny-model
  tests do this.
- Turning LoRA off with `scale = 0` is exact, so "Original" sampling doesn't need a
  second copy of the model (SPEC-engine: Sampling).

Reproduce: `.venv/bin/python -I spikes/mlx-step/spike.py` and `.venv/bin/python -I spikes/mlx-step/gradcheck.py`.
The `PASS` field in spike.py's output is false only because its accumulation threshold
was set for float32. Read the float32 result from gradcheck.py.
