# Spec: the engine on PyTorch

Status: **approved** 2026-12-24. Module id: `engine`. Changes
[SPEC-engine](SPEC-engine.md); everything there that isn't mentioned here stands.

## Why

Windows and Linux laptops should be able to join, and PostLab should be able to use the wider PyTorch
ecosystem. One engine for every machine also means they all train the same 4-bit weights: MLX and
bitsandbytes round them differently, so a mixed pool would train slightly different models.

[Measurements](SPEC-engine.md#measured-on-a-mac-2026-12-24) show 4-bit training works on a Mac, at 1.5 to
1.9 times MLX's step time.

## Decisions

1. **PyTorch replaces MLX; there is no second engine.** MLX is deleted once the gate below passes.
2. **After 0.4.** 0.4 finishes its two-Mac test on MLX. This is the next release.
3. **Mac first, then Linux and Windows,** as two releases.
4. **Stack:** `torch`, `transformers`, `peft`, `bitsandbytes`, and `kernels` for the Metal kernels.
5. **Models:** `unsloth/<name>-bnb-4bit` replaces `mlx-community/<name>`. They are already 4-bit, so
   a 7B download stays far smaller than the original's 15 GB. safetensors only, and never
   `trust_remote_code`.
6. **Adapters in PEFT format:** `adapter_model.safetensors` and `adapter_config.json`.
7. **Training maths:** rank and scale 20 stay (`lora_alpha` = rank × 20). 4-bit layers compute in
   float16 on Macs, LoRA weights are float32, and AdamW uses bias correction. Loss curves will
   fall faster than in 0.4 at the same learning rate.
8. **Metal kernels are native code from the Hugging Face Hub.** The engine pins the exact
   commit and fetches it (1 MB) with the model, before a job starts. If it can't, or before macOS 26, it
   trains without them: the same results, up to 1.6 times slower.

## What changes

| Part | Change |
|---|---|
| `session.py`, `sampling.py` | Rewritten. Same methods, same behaviour |
| `checkpoints.py`, `weights.py` | New file names; safetensors read and written through torch |
| `guards.py` | New model pattern; the memory factor of 1.5 is measured again |
| `app.py`, `types.py` | `/info`: `mlx_version` becomes `engine` (for example `torch 2.16.0`) |
| Desktop app | Model list, setup text and download size, the host's version line |
| Tests | The tiny Llama comes from `transformers`; the same cases |

The HTTP API is otherwise unchanged, and so are the SDK's names, the recipes' logic, iroh and pairing.

**Existing data.** Hosts already delete checkpoints 24 hours after last use, so nothing is converted:
finish running jobs before updating. Adapters already downloaded still work with mlx-lm. A 0.4 app and
a new one can't share a job; the app says to update instead of failing with a parse error.

## Release 1: Mac. The gate for deleting MLX

1. Every fast engine, SDK and recipe test passes on the torch engine.
2. On the tiny model in float32: accumulated gradients match one combined batch, and sampling with the
   adapter off matches the base model.
3. A saved adapter loads in stock `peft` and gives the same tokens at temperature 0.
4. 50 pirate steps on the M2 end at a loss no worse than MLX's, at no more than twice its step time.
5. **7B in 4-bit trains on the friend's 16 GB Mac** without running out of memory.
6. macOS 15 without the Metal kernels: measured, then either supported or the minimum becomes macOS 26.
7. A fresh install, Self-test and a two-Mac job pass from the notarized app.

## Release 2: Linux and Windows

- Host facts, power and keep-awake for each system (`guards.py` and the Rust core are Mac-only).
- NVIDIA first. AMD after that. Laptops with no supported GPU can send jobs but not host.
- Setup picks the right PyTorch build for the machine.
- Gate: a Mac sends a job to a Linux and a Windows laptop, and gets back an adapter that works.

## Out of scope

- Distributed training over iroh, and DPO, RL and custom losses: each needs its own spec. This makes
  them easier but doesn't provide them.
