# The same training with and without PostLab

`a_run.py` is an ordinary Tinker script. It trains Qwen 3 0.6B on GSM8K. `plain.py` does the same with
transformers, PEFT and torch, without PostLab: the same tokens, the same weights to begin with, the same settings.

```sh
cd python
python ../scripts/one-mac.py ../reference/a_run.py OUT --steps 20 --examples 8 --seed 0
python ../reference/plain.py OUT unsloth/Qwen3-0.6B-bnb-4bit
python ../reference/keep.py OUT qwen3-0.6b-seed0
```

`results/` has the numbers of every step, and the commit, versions, Mac and settings they come from.

## What they show

Qwen 3 0.6B in 4 bits, 20 steps of 8 examples, rank 16, on an M2 with 8 GB, 2026-12-31:

| Seed | Loss at first, PostLab / plain | At the end | Apart, mean / most | Seconds a step | Answers apart, mean / most |
|---|---|---|---|---|---|
| 0 | 1.4559 / 1.4573 | 0.7569 / 0.7580 | 0.0018 / 0.0040 | 9.6 / 10.1 | 0.023 / 0.35 |
| 1 | 1.5158 / 1.5182 | 0.6904 / 0.6897 | 0.0009 / 0.0026 | 12.9 / 10.1 | 0.021 / 0.14 |
| 2 | 1.1907 / 1.1895 | 0.6104 / 0.6101 | 0.0012 / 0.0039 | 11.5 / 9.8 | 0.022 / 0.17 |

- **Loss apart:** the loss per token of a step, PostLab's against the plain trainer's.
- **Answers apart:** how likely the model said a token was when it wrote it, against what training sees for the
  same token. RL counts on these being the same. The numbers are rounded to 16 bits, and many answers are written
  at once, so they aren't exactly.
- **A saved state** went on with exactly the same two losses after loading as without.

## What they don't show

- That a longer run, another model or other data ends the same. It's 20 steps of one small model on one kind of Mac.
- That PostLab gives the same as Tinker's own service. The models are smaller, in 4 bits, and Tinker's are its own.
- That the model gets better at maths. 160 examples are too few to tell.
- Which is faster. The Mac did other things too while some of these ran.
- Several Macs. `scripts/cloud/ask.sh shares` trains the same on two separate Macs and on one, and compares.
