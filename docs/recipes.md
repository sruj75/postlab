# Recipes, and what they were proven on

A recipe is a way to train that people use again and again. `postlab recipes list` shows them. Each is **proven** only when:

1. **The method is established:** published, and used by others.
2. **Its settings are the ones we measured with.** If a default changes, a test fails until the recipe is proven again.
3. **It works each time, not once:** on public data, three runs with different seeds all beat the untrained model on data held back from training. That's for the smallest
   model. Every other model needs one such run.

On a model without a proof a recipe still runs, and says so.

## Where the methods come from

| Recipe | Method |
|---|---|
| `Chat` | Supervised fine-tuning with LoRA adapters ([Hu et al., 2021](https://arxiv.org/abs/2106.09685)) on 4-bit models ([Dettmers et al., 2023](https://arxiv.org/abs/2305.14314)). Only the assistant's words count |
| `Preferences` | Direct preference optimization ([Rafailov et al., 2023](https://arxiv.org/abs/2305.18290)). Compared with the model as it was before training |
| `Teacher` | Learning from another model's answers ([Kim and Rush, 2016](https://arxiv.org/abs/1606.07947)), or from its own with a long prompt ([Askell et al., 2021](https://arxiv.org/abs/2112.00861)) |
| `RightAnswers`, `Reward` | Several answers to each question, and each counts by how much better it was than the others: GRPO ([Shao et al., 2024](https://arxiv.org/abs/2402.03300)), with the limit on how far a step may go from PPO ([Schulman et al., 2017](https://arxiv.org/abs/1707.06347)) |

## Results

Written by `scripts/prove-recipe.py` into `python/src/postlab/training/recipes/proven.json` and here.

<!-- results -->
| Recipe | Model | Trained on | Measured | Before → after, each run | Date |
|---|---|---|---|---|---|
| `Chat` | `Qwen/Qwen3-0.6B` | 120 examples of `HuggingFaceH4/no_robots`, 30 steps | Loss on 40 held back | 3.163 → 2.377<br>3.163 → 2.365<br>3.163 → 2.37 | 2026-12-29 |
| `Teacher` | `Qwen/Qwen3-0.6B` | 75 examples of `HuggingFaceH4/no_robots`, 18 steps | Loss on 25 held back | 1.928 → 0.8557<br>1.452 → 0.6969<br>1.598 → 0.7364 | 2026-12-29 |
<!-- end -->

## Doing it again

```
postlab start scripts/prove-recipe.py chat
postlab start scripts/prove-recipe.py chat --model Qwen/Qwen3-1.7B --seeds 1
```

PostLab must be open, with a Mac that has room for the model.
