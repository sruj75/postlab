# Models, and which ones we've tested

`scripts/check-model.py` tests a model on one Mac, with the real 4-bit file. For each one:

1. **It learns.** 50 steps on the pirate examples. The loss on examples it never trained on has to fall.
2. **It fits.** One example of 2,048 tokens, which every Mac takes. The memory it uses has to stay under what PostLab says the model needs,
   because that's how PostLab decides which Macs may train it.
3. **Its result works elsewhere.** The adapter is loaded with plain `transformers` and `peft`, and has to answer with the same words.

Measured on an M2 MacBook with 8 GB on 2026-12-28, one run each. Speed is while training with batches of 4, and changes with what else the Mac is doing.

| Model | Loss on unseen examples | Memory | In plain `peft` | Speed | |
|---|---|---|---|---|---|
| `Qwen/Qwen2.5-0.5B-Instruct` | 4.08 → 2.27 | 0.82 of 1.14 GB | same words | 195 tokens/s | Passed |
| `Qwen/Qwen3-0.6B` | 5.17 → 2.05 | 1.00 of 1.3 GB | same words | 101 tokens/s | Passed |
| `meta-llama/Llama-3.2-1B-Instruct` | 4.72 → 1.89 | 1.61 of 1.9 GB | same words | 113 tokens/s | Passed |
| `Qwen/Qwen2.5-1.5B-Instruct` | 3.60 → 1.97 | 1.29 of 2.1 GB | same words | 80 tokens/s | Passed |
| `Qwen/Qwen3-1.7B` | 7.13 → 1.62 | 1.39 of 2.4 GB | same words | 44 tokens/s | Passed |

**Not tested by us:** Llama 3.2 3B, Qwen3 4B (both), Qwen2.5 7B, Llama 3.1 8B, Qwen3 8B, 14B and 32B. They need a Mac with more memory than ours has free. The app
and this page say so until one has run the check:

```
cd python && .venv/bin/python ../scripts/check-model.py Qwen/Qwen3-4B
```

The third check loads the model in 16-bit "float16", which PostLab also trains with. The files ask for another 16-bit kind, "bfloat16", that rounds
differently, and there a word can come out differently when two are almost equally likely.
