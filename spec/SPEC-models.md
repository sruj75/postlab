# Spec: models

Status: **approved** 2026-12-28, as it is now 2027-01-02. Module id: `models` ([map](capability-map.md)). Which models can be trained, and how long an example may be. What was tested is in
[docs/models.md](../docs/models.md).

## Objective

Someone coming from Tinker finds the models they know, under the same names, as far as laptops can hold them.

## The list

"Needs" is the engine's rule, measured on the smallest ones: the weights × 1.5 + 0.5 GB. The list is in `python/src/postlab/models.py`.

| Name in scripts | Needs |
|---|---|
| `Qwen/Qwen3-0.6B`, `-1.7B` | 1.3, 2.4 GB |
| `Qwen/Qwen3-4B`, `Qwen/Qwen3-4B-Instruct-2507` | 4.2 GB |
| `Qwen/Qwen3-8B` | 9.0 GB |
| `Qwen/Qwen3-14B`, `Qwen/Qwen3-32B` | 14.4, 27.3 GB. On one Mac if it's big enough, otherwise on several |
| `meta-llama/Llama-3.2-1B-Instruct`, `-3B-Instruct` | 1.9, 3.6 GB |
| `meta-llama/Llama-3.1-8B-Instruct` | 8.5 GB |
| `Qwen/Qwen2.5-0.5B-`, `-1.5B-`, `-7B-Instruct` | 1.1, 2.1, 8.3 GB |
| `Qwen/Qwen3.5-4B`, `Qwen/Qwen3.5-9B` | Not yet, see below |

- **Any other `unsloth/<name>-bnb-4bit`** works by that name, marked "Not tested by us".
- `get_server_capabilities` lists the models that fit a Mac that's online now.
- An unknown or too big model is refused with the reason and the ones that work.
- **Tinker's tools have chat formats for Qwen 3 and 3.5, but none for Llama or Qwen 2.5.** They pick one by name only for Qwen 3 4B Instruct 2507, 8B, 32B and Qwen 3.5; scripts for the others name it themselves (checked
  2026-12-28).

**The files are the limit, not the engine.** Tiny random versions of 11 families trained on it unchanged: Qwen 2, 3 and 3.5, Llama, Phi 3, Gemma 2 and 3, Mistral, Ministral 3, and two mixture-of-experts ones. But we train
models that are already in 4 bits, from Unsloth.

**Not possible for now, and the script is told why:** gpt-oss, Qwen 3.6 and 4, DeepSeek, Kimi, GLM and Nemotron. In a mixture of experts the experts aren't ordinary layers, so they stay at 16 bits (Unsloth's "4-bit" gpt-oss
20B is 41 GB), and LoRA would only reach the attention layers. Inkling is a new kind of model we haven't tried. Qwen 3.8 27B could be split over several Macs.

## How long an example may be

Each Mac works it out from its memory: what's left after the model, the adapter and what training takes whatever the length, divided by what each token keeps until its gradients are done (measured, in
[docs/models.md](../docs/models.md)). At least 2,048 tokens, in steps of 512, and never more than the model was made for. A script is told one limit, which holds on every Mac online that could have the run.

## Qwen 3.5

Tinker's docs use it most, and only individual people have uploaded it in 4 bits. **PostLab makes its own files** from Qwen's originals (Apache 2.0), text part only, with a script in the repository. They're published on a
PostLab account on Hugging Face, and the engine names the exact commit it uses. Approved, and not done yet.

| Considered instead | Why not |
|---|---|
| Files other people uploaded | Nobody we know stands behind them, and they can change or vanish |
| Each Mac makes its own | A 9.3 or 19.3 GB download for each Mac, instead of about a quarter |

They join the list only if a real 4B trains on the M2 at a usable speed: its newer kind of attention may be slow on a Mac.

## Getting tested

A model counts as tested once `scripts/check-model.py` passes on a real Mac with the real files:
1. 50 steps lower the held-out loss, at the learning rate Tinker's tools advise, or 1e-4 if they have none.
2. Memory stays under the "Needs" figure with a 2,048-token example.
3. The downloaded adapter works in stock `peft` with the same tokens at temperature 0.

The 8B and 14B can only be checked on a Mac with 16 GB, and by splitting. Until then they're marked "Not tested by us".

## Testing

Every name maps to one file repository; every "not possible" has its message; tiny versions of each family train in the fast tests.

## Success criteria

1. A script written for Tinker with `Qwen/Qwen3-4B-Instruct-2507` runs without a changed name.
2. Each listed model has a passing line in `docs/models.md`, or carries the "Not tested by us" mark.
3. No model is downloaded to a Mac that can't hold it.

## Boundaries

- **Always:** safetensors only, a fixed commit for files we publish, the model's licence shown.
- **Ask first:** publishing anything on Hugging Face; a model whose licence isn't Apache, MIT or Llama's.
- **Never:** `trust_remote_code`; a different model than the one asked for.

## Out of scope

Images and audio, mixture-of-experts models, sizes below 4 bits, models in full precision.
