# Spec: ready-runs — V1

Status: **approved** 2026-12-28 with [plan-0.6](../tasks/plan-0.6.md) (part 1; part 2 is a draft). Its interface is a same-to-same copy of Modal's, as the user asked on 2026-12-28. Module id:
`ready-runs` ([map](capability-map-0.6.md)). Builds on [SPEC-gateway](SPEC-gateway.md) and, for RL, [SPEC-rl](SPEC-rl.md).

## Objective

Pick a model, data and a recipe, and train. It's Modal's Dojo with one line changed: the import. What runs on Modal's GPUs there runs on your
network's Macs here.

```python
from postlab.dojo import HuggingFaceDataset, Qwen3_0_6B, Qwen3_0_6B_Recipe, TrainConfig   # was: from modal_dojo import …

config = TrainConfig(
    model=Qwen3_0_6B(),
    dataset=HuggingFaceDataset("HuggingFaceH4/no_robots", input_column="messages", input_format="messages"),
    recipe=Qwen3_0_6B_Recipe(loss_type="sft_loss", num_epoch=3),
)
run = config.launch()
print(run.training_run_id)
```

**Two ways in, side by side.** Dojo's way is ready-made. Spindle's way, your own Tinker code, is complete control ([SPEC-gateway](SPEC-gateway.md),
[SPEC-parity](SPEC-parity.md)). Neither comes first, and both get the same Macs, speed and page in the app.

**Two shelves of recipes.** Modal's, below, are a few settings. Tinker's are the scripts in its cookbook, which you can open and change. PostLab has both.

## Tinker's recipes

The cookbook (Apache-2.0) runs **unchanged**, with its own commands. Only the address, the key and a model that fits our Macs differ:

```
python -m tinker_cookbook.recipes.chat_sl.train model_name=Qwen/Qwen3-4B-Instruct-2507 max_length=2048 log_path=~/tinker-runs/my-first
```

- `max_length` is needed because the cookbook allows 16,384 tokens by default, and we take 2,048 for now.
- `log_path` lets the same command carry on after an interruption.
- **The cookbook knows only some of our models by name:** Qwen 3 4B Instruct 2507 and 8B, and later Qwen 3.5 4B and 9B. For Qwen 3 0.6B, 1.7B and Llama its commands stop with an error
  before they reach us. Dojo's way and your own code work with all of them.

The app's start page lists them, each with its command to copy and such a model already filled in. These are the nine Tinker shows on its own page:

| Recipe | In the cookbook | Comes with | What you need besides PostLab |
|---|---|---|---|
| Supervised fine-tuning | `chat_sl` | first release | — |
| Math RL | `math_rl` | `rl` | — |
| Async RL | the RL trainer's `AsyncConfig` | `rl` | — |
| RLHF | `preference/rlhf` | `rl` | — |
| On-policy distillation | `distillation` | `rl` | The teacher must fit our Macs too |
| Prophet Arena forecasting | `forecasting` | `rl` | — |
| DeepCoder replication | `code_rl` | `rl` | Docker on your own Mac, where the written code is tested |
| Search-R1 replication | `search_tool` | `rl` | A search index and a Gemini key. The cookbook's full Wikipedia index wants 160 GB of memory, so a smaller one |
| Terminal agents | `harbor_rl` | `rl` | Harbor's sandboxes: your own Docker, or an account with a provider |

Tinker starts most of these with 9 to 1,000 billion parameter models. With ours they run the same way but reach lower scores, and terminal agents most of all.
The page says so. The rest of the cookbook is tested the same way in [SPEC-parity](SPEC-parity.md).

Code that a model writes is never run on another member's Mac.

The [cookbook](https://tinker-docs.thinkingmachines.ai/cookbook/) is more than recipes: training loops to build on, chat formats, over 20 benchmarks, and
joining an adapter to its model or publishing it. All of that runs on your own Mac and only calls the Tinker interface, so it isn't rebuilt here, only tested.

## What we copy from Modal

Read from `modal-dojo` 0.1.3 on 2026-12-28. It's under the MIT licence, so its dataset and answer-reading code can be used with its notice.

| Dojo | Here |
|---|---|
| `TrainConfig(model, dataset, recipe, eval_dataset, resume_from_checkpoint)`, `.launch()`, `.train()` | The same |
| `HuggingFaceDataset`, `DatasetConfig` to subclass, `OnlineRollout` | The same, arguments included |
| One model class and one recipe class per model: `Qwen3_4B`, `Qwen3_4B_Recipe`; `HFModelConfiguration` | The same for Qwen 3 0.6B, 1.7B, 4B and 8B. Dojo has none for Llama, so ours are named in its style and listed as additions |
| `TrainingRun`: `from_id`, `done`, `wait`, `result`, `checkpoints`, `latest_checkpoint`, `model`, `close`, `wait_all`, `with` | The same |
| `Checkpoint`, `CheckpointType.lora` | The same: always an adapter in PEFT's format |
| `async def reward(args, sample, **kwargs)` with `sample.response`, `.label`, `.metadata`; `model.parse_response` | The same. **It runs on your own Mac** |
| `Endpoint.launch(model, checkpoint)`, `.chat`, `.url`, `.stop` | A Mac answers, under a localhost address. In the first release that's the Mac that trained it, for 24 hours, and not while a run is going. Later any idle one |
| `EvalConfig`, `EvalResult` | The same |
| `TrainingGroup`: sweeps | The same, one run per idle Mac |
| Metrics to the dashboard by default, or to Weights & Biases | The same; the dashboard is the app |
| `modal-dojo run list · get · recipe · logs`, `cleanup`, `skills install`, `open` | `postlab run …` and so on |

### Starting with one sentence

Modal's [introduction](https://modal.com/blog/get-started-with-llm-training-on-modal) starts with a prompt for a coding agent: "Use Modal Dojo to train [model] on [dataset]
to replace [agent]". The same works here. `postlab skills install` teaches your agent both kinds of recipes, which models fit your network, and how to read a
run's status, logs and answers from the command line. The start page has the sentence to copy.

### The recipe's settings

| Settings | Here |
|---|---|
| Training: `loss_type`, `num_epoch`, `num_rollout`, `rollout_batch_size`, `n_samples_per_prompt`, `global_batch_size`, `lr`, `lr_decay_style`, `weight_decay`, Adam's betas, `eps_clip`, `save_interval`, `eval_interval`, … | Do what they do in Dojo |
| Answers: length, temperature, top-p, stop tokens, `apply_chat_template_kwargs`, `custom_rm_function`, `custom_generate_function` | Do what they do in Dojo |
| `max_tokens_per_gpu`, also `"auto"` | How much one Mac takes at once. We always find it out by ourselves |
| Hardware and parallelism: `gpu_type`, nodes, tensor and pipeline sizes, `sglang_*`, `image_overlay`, region, memory | Accepted, and said once: "PostLab picks the Macs". They only change where the work runs |
| Anything that would change the result and that we don't have, such as `use_critic` | Refused by name before anything starts |

## Where it can't be the same

- **A Dojo run goes on without your computer. Ours needs it.** The loop, the data and your reward function stay on your Mac, and only the heavy work goes to
  friends' Macs. Closing the terminal is fine: the run has its own process. When your laptop sleeps or shuts down, the run stops where it is and carries on
  later, as described in "Stopping and carrying on". `launch()` says this once, and so does the run's page.
- **Dojo trains all of a small model's weights; we train a LoRA adapter.** That's what fits on laptops. A learning rate meant for all weights (Dojo's is 5e-7)
  is far too low for that, so our recipes come with Tinker's advice instead, and a very low one given by hand gets a warning.
- **A `custom_generate_function` that imports Slime or Miles** can't run, since those need NVIDIA GPUs. The same function gets a PostLab helper for asking the model.
- **`HarborTasks` and `Sandbox`** need Modal's sandboxes. Not in this version; Tinker's terminal recipe covers it.
- **Models:** those that fit our Macs. Dojo's bigger ones are refused with the reason.
- **Examples longer than 2,048 tokens** are left out, and the run says how many. Dojo takes longer ones.
- **`Endpoint`** answers whole, not word by word (`stream`), and up to 1,024 tokens. It asks for `TINKER_API_KEY` where Dojo asks for a Modal token.
- `run.modal_app_url` and its like open the run in PostLab instead.

## What we add to Dojo

**Held-out data when fine-tuning.** Dojo refuses `eval_dataset` with `loss_type="sft_loss"`; we accept it. It's the only honest way to see that a model learned
more than its examples:

```python
dataset=HuggingFaceDataset("HuggingFaceH4/no_robots", hf_split="train[:9000]", input_column="messages", input_format="messages"),
eval_dataset=HuggingFaceDataset("HuggingFaceH4/no_robots", hf_split="train[9000:]", input_column="messages", input_format="messages"),
```

- Held-out loss is measured before the first step and after the last, and every `eval_interval` steps if that's set. Nothing is learned from it.
- It's a second line in the run's chart. Without `eval_dataset` there's no such line, as in Dojo.
- A script that uses it doesn't run on Modal unchanged. The docs say so next to the example.

## Stopping and carrying on

Two different things share the word "resume", and we keep them apart:

| | Weights | Optimizer's memory | Learning-rate schedule, step count, place in the data |
|---|---|---|---|
| **A new run from a checkpoint:** `resume_from_checkpoint=checkpoint`, as in Dojo | Kept | Fresh | From the start |
| **The same run after an interruption,** as in Tinker's cookbook | Kept | Kept | Where it was |

- **A new run from a checkpoint** gets its own ID. It's for a second stage, such as harder data.
- **The same run** keeps its ID and its charts. After sleep, or when another Mac is needed, it carries on by itself. After a restart of your Mac, or a crash, it's
  **Continue** on its page or `postlab run resume <id>`. Dojo has this too, by pointing `recipe.load` at the run's checkpoints, and that works here as well.
- For this, a run saves its full state every 10 minutes, whatever `save_interval` says. Only the newest two are kept (so one is whole while the next is written), and they
  aren't listed in `checkpoints()`, which holds only the ones you asked for. At most the last 10 minutes of work are done again.
- **In the first release a saved state stays on the Mac that trained,** for 24 hours. A run cut off for longer, or whose Mac is gone, can't carry on, and its page
  says so. [SPEC-movable-runs](SPEC-movable-runs.md) removes that limit by keeping states on your own Mac.
- **Tinker's recipes** need nothing from us: started again with the same `log_path`, the cookbook restores weights, optimizer and place by itself.

## Under the hood

A recipe is ordinary Tinker code, running on your Mac and talking to the gateway like anybody's script. So everything the network does for own code
holds for recipes, and there's only one way for work to reach a Mac.

- Fine-tuning: examples are cut and weighted as the model's chat format says, only the assistant's words count.
- RL: `rollout_batch_size` questions × `n_samples_per_prompt` answers, rewards, GRPO's advantage within each group, then the clipped loss (`ppo`, with Dojo's
  `eps_clip` and `eps_clip_high` as limits), in steps of `global_batch_size`.
- Dojo averages the loss over samples and Tinker sums it over tokens. We work it out Dojo's way, so its settings mean the same.

## What the app shows

What Dojo's dashboard shows: status and progress, where each step's time went, every number with a search, and with RL the rewards and each answer with its trace.
It's all in [SPEC-dashboard](SPEC-dashboard.md). Unlike your own code, a recipe knows its number of steps, so its page has progress and time left.

## It comes in two parts

1. **Fine-tuning**, with the first release (0.6): the cookbook's `chat_sl`, and Dojo's `loss_type="sft_loss"`, runs, checkpoints, resuming, `Endpoint`, the command line, the skill for coding agents.
2. **RL**, with the `rl` release: the cookbook's other recipes, rewards, own generate functions, evals, sweeps, and the answers in the app.

## How it's built

- `python/src/postlab/dojo/`: `config.py`, `data.py`, `models.py`, `recipes.py`, `run.py`, `train_sft.py`, later `train_rl.py` and `endpoint.py`.
- It's installed in the **user's** Python, with `datasets`. Modal's own package isn't needed. The start page has the command, which installs from inside the app, so its version always
  matches and nothing has to be on PyPI.
- A run has a folder of its own, `rent/runs/<id>/` in PostLab's folder: its settings, its examples until it's complete, and its log. So any script finds it by ID. Its
  charts are in the app's job folder, where every run's are; the gateway goes on in the same one when the run is carried on. No key is written to either.
- The address and the key come from the environment, as in Tinker. Carrying on needs them there again.
- The app's New fine-tune form stays as it is. Making it use this is a later decision.

## Testing

- **Against Dojo itself:** a test reads the pinned `modal-dojo` package's public names, arguments and recipe settings. Each one is the same here, or on the list of
  differences or additions with its reason.
- Dojo's own guide and tutorial code, with only the import changed, runs with a tiny model.
- Dataset rows are identical to what Dojo's classes make of the same data.
- Carrying on: a run stopped halfway and continued ends with the same weights as one never stopped. A new run from a checkpoint starts with a fresh optimizer at
  step 0.
- Held-out data changes nothing in training: the same weights with and without `eval_dataset`.
- A reward that fails or returns nonsense stops the run and names the question.
- **By hand:** the example above on the real Macs in our network.

## Success criteria

1. The code samples in Dojo's fine-tuning guide run with only the import changed.
2. With `eval_dataset` added to the example above, held-out loss is lower after the run than before it.
3. `TrainingRun.from_id` works from another script while the run goes on. The run survives closing the terminal, and carries on after the laptop slept for 10 minutes.
4. No setting is ever ignored silently.
5. With the skill installed, a coding agent starts a correct fine-tuning run from one sentence.
6. The cookbook's `chat_sl` trains from the command the app shows, and carries on when it's started again after being stopped.

**With part 2:**

7. Modal's introductory example (GSM8K with its own reward function) runs with only the import and the model changed, and so does Dojo's RL basics tutorial without its image settings.
8. Each of the nine Tinker recipes starts from the command the app shows and trains a small model, or the app says what is missing.

## Boundaries

- **Always:** keep Modal's notice with code taken from Dojo; name what differs.
- **Ask first:** putting the package on PyPI; following a newer Dojo.
- **Never:** send a reward or generate function to another Mac; copy code from Spindle, whose repository has no licence.

## Out of scope (deferred)

Harbor and sandboxes, images and sound, Trackio, making our own better defaults than Dojo's.
