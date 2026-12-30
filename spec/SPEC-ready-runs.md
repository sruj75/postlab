# Spec: ready-runs (recipes) — V1, second draft

Status: **approved** 2026-12-29 (part 1; part 2 is a draft). The first draft was approved on 2026-12-28 and its part 1 mostly built. This one replaces it, because
the user corrected what a recipe is. What changes is listed at the end. Module id: `ready-runs` ([map](capability-map-0.6.md)). Builds on
[SPEC-gateway](SPEC-gateway.md) and, for the later recipes, [SPEC-rl](SPEC-rl.md).

## Objective

**A recipe is a template for a way of training that is known to work.** People who train models use it day to day, so they don't write the same code again: pick it, put in your
data, start. It isn't an example to read, and it isn't tied to one dataset. Someone who needs more control goes on from the recipe to its code.

```python
from postlab import TrainConfig, recipes

run = TrainConfig(
    model="Qwen/Qwen3-0.6B",
    dataset="support-chats.jsonl",
    recipe=recipes.Chat(),
).launch()
```

It always has this shape: model, data, recipe, launch. The next job changes one line.

**Who it's for:** developers and researchers who already know what they want to train, and do it often.

## What we assume

1. There's **one list** of recipes, PostLab's own. No second shelf, no gallery of examples.
2. **No outside brand in the product:** not in the app, the commands, package and class names, messages, or what coding agents are taught. Exceptions: licence notices, which we must
   keep, and names people need to find their things (models, Hugging Face, Weights & Biases).
3. "Use your own code" stays a panel of its own. A recipe's code leads there.
4. Training is started from code, and the app shows it. Today's form stays, one click away.

## The recipes

| Recipe | You bring | What it does | Needs RL |
|---|---|---|---|
| **Chat** | Conversations, or questions with answers | Learns to answer like your examples | No |
| **Preferences** | Pairs of a better and a worse answer | Learns which answers people prefer | No |
| **Teacher** | Your questions, and a stronger model or a long prompt | The teacher answers, your model learns to do the same without it | No |
| **RightAnswers** | Questions with known answers | Tries, checks itself, improves | Yes |
| **Reward** | Questions and a scoring function | Tries, is scored your way, improves | Yes |
| **Coding** | Problems with tests | Writes code, runs the tests, improves | Yes |
| **Tools** | Tasks and tools, such as search or a terminal | Acts, sees what happened, improves | Yes |

- **Preferences and Teacher don't wait for RL.** The calls they need already work in the gateway. The recipes themselves aren't written or tried yet.
- A public dataset for one subject is a use of a recipe, not a recipe: maths is a use of RightAnswers.
- Tools, tests and scoring functions run on your own Mac, never on another member's. Coding needs Docker there.
- One small sample dataset comes with each recipe, only for trying it out before your own data is ready.

### What "proven" means

A recipe is listed as ready only when all of this is true. Until then the app says "later".

1. **The method is established:** published, and used by others. `docs/recipes.md` names where it comes from.
2. **Its default settings come from our own measurements** on Macs in our network, for each model it's offered with.
3. **It works each time, not once:** on a real public dataset, three runs with different seeds all beat the untrained model on data held back from training. That's for the smallest
   model. Every other model needs one such run.
4. **The result is written down** in `docs/recipes.md`: data, settings, time, before and after.

"Better" is measured per recipe: held-out loss for Chat and Teacher, how often the better answer is preferred for Preferences, average reward on held-back questions for the rest.

**Chat isn't proven yet by this rule.** So far it had one real run of 10 steps.

### What each recipe brings along

- Good settings for the chosen model. You may change them, but don't have to.
- A check of your data before anything starts: what's wrong, and in which line.
- **Held-back data by default:** a tenth of the examples, at most 100, unless you give your own `eval_dataset` or say `hold_back=0`. With fewer than 20 examples all are trained on.
- **It says so when it isn't proven** on the chosen model, and runs all the same.
- Everything a run has: its page, going on after the terminal closes, carrying on after a break, chatting with the result.

### Your data

`dataset` takes any of these:

- **A file on your Mac** (`.jsonl`), in the formats the app's form reads today. This is new: so far recipes only take datasets from Hugging Face, and private
  data shouldn't have to go there first.
- `HuggingFaceDataset(...)`, for a dataset there.
- Your own class with `rows()`, for anything else.

## From a recipe to code

Each step starts from the one before, so nobody has to begin again with an empty file.

| You want | You do |
|---|---|
| Just train | `recipes.Chat()` |
| Change a setting | `recipes.Chat(num_epoch=3, lr=2e-4)` |
| Bring your own scoring | `recipes.Reward(reward=my_reward)` |
| Change how it trains | `postlab recipes copy chat my_chat.py`, change it, `postlab start my_chat.py` |
| Start from nothing | Your own code ([SPEC-gateway](SPEC-gateway.md)) |

- **The copy is one readable file, under 150 lines:** the loop, the loss and the order of the data are in it to change. Reading data, saving and carrying on stay calls to PostLab. A run
  keeps the code it was started with, so changing the file later doesn't change it.
- **Unchanged, it trains exactly what the recipe trains:** same data, same seed, same weights.
- It's the same code the recipe runs, not a second version kept beside it.
- The app has **Open the code** at every recipe, in Basic too.

## Commands

```
postlab recipes list                      # what there is, and what each was proven on
postlab recipes copy chat my_chat.py      # its code, yours to change
postlab start my_script.py                # runs your own code; address and key are filled in
postlab run list | get | recipe | logs | stop | resume
postlab skills install                    # teaches a coding agent all of this
```

**A coding agent can do it from one sentence:** "Use PostLab to train Qwen 3 0.6B on support-chats.jsonl so it answers like our support team." The start page has it to copy.

## Runs, settings and results

This part is built, and stays as it is apart from its names.

| | |
|---|---|
| `TrainConfig(model, dataset, recipe, eval_dataset, resume_from_checkpoint)`, `.launch()`, `.train()` | Starts a run |
| `TrainingRun`: `from_id`, `done`, `wait`, `result`, `checkpoints`, `latest_checkpoint`, `model`, `close`, `wait_all`, `with` | Follows it, also from another script |
| `Checkpoint` | Always an adapter in PEFT's format |
| `Endpoint.launch(model, checkpoint)`, `.chat`, `.url`, `.stop` | Asks the trained model. In the first release on the Mac that trained it, for 24 hours, and not while a run is going |
| With RL: `async def reward(args, sample, **kwargs)`, `EvalConfig`, `TrainingGroup` for sweeps | As in the first draft |

**Settings keep their names:** `num_epoch`, `lr`, `global_batch_size`, `eval_interval`, `save_interval`, `lora_rank` and so on, and for RL `num_rollout`, `rollout_batch_size`,
`n_samples_per_prompt`, `eps_clip` … Hardware and parallelism settings are accepted, and said once: "PostLab picks the Macs". A setting that would change the result and that we don't
have is refused by name before anything starts.

**Limits, said where they matter:**

- **A run needs your Mac.** The loop, the data and your functions stay there. While it sleeps the run waits, then carries on.
- A LoRA adapter is trained, not all of the model's weights.
- Examples longer than what the Macs online have memory for (at least 2,048 tokens) are left out, and the run says how many.
- `Endpoint` answers whole or in pieces, of any length the model takes.

## Stopping and carrying on

| | Weights | Optimizer's memory | Schedule, step count, place in the data |
|---|---|---|---|
| **A new run from a checkpoint:** `resume_from_checkpoint=checkpoint` | Kept | Fresh | From the start |
| **The same run after an interruption** | Kept | Kept | Where it was |

- **A new run from a checkpoint** gets its own ID. It's for a second stage, such as harder data.
- **The same run** keeps its ID and charts. After sleep, or when another Mac is needed, it carries on by itself. After a restart or a crash it's **Continue** on its page, or
  `postlab run resume <id>`.
- For this, a run saves its full state every 10 minutes, whatever `save_interval` says. Only the newest two are kept, and they aren't in `checkpoints()`. At most the last 10 minutes
  are done again.
- **In the first release a saved state stays on the Mac that trained,** for 24 hours. A run cut off for longer, or whose Mac is gone, can't carry on, and its page
  says so. [SPEC-movable-runs](SPEC-movable-runs.md) removes that limit.

## Under the hood

A recipe is ordinary code on your Mac that talks to the gateway like anybody's script. So everything the network does for own code holds for recipes, and there's only
one way for work to reach a Mac.

- **Chat:** examples are cut and weighted as the model's chat format says. Only the assistant's words count.
- **Preferences** (DPO): how likely the untrained model finds both answers, then the loss worked out on your Mac.
- **Teacher:** the teacher writes an answer to each question, once, and keeps them in the run's folder. Then it's Chat. A stronger teacher has to fit on a Mac in the network too. Learning from
  the teacher word by word while the model itself writes (on-policy) comes with `rl`.
- **RL recipes:** `rollout_batch_size` questions × `n_samples_per_prompt` answers, rewards, the advantage within each group (GRPO), then the clipped loss.
- The loss is averaged over samples, so a setting means the same for any batch size.

## Compatibility, underneath

Not shown or advertised in the product, but kept and tested:

- **Scripts written for `modal-dojo` 0.1.3** run with only their import changed. The shape, setting names and dataset classes above come from it, and its per-model names (`Qwen3_0_6B`,
  `Qwen3_0_6B_Recipe`) are accepted too. These mean exactly what they do there: no held-back data unless asked for. Its error classes have our names.
- **Scripts written for `tinker`,** the `tinker-cookbook`'s among them, run unchanged as own code. In our tests they show that the gateway is right. We don't list, copy or teach them.

## What the app shows

- **Start page: Use a recipe** has the one list, each with one line on what it does, what you bring, the models it was proven on, the code to copy, and **Open the code**.
- **Your own data is the default.** **Try a sample** is there for a first look.
- Recipes that aren't ready say "later".
- A recipe knows its number of steps, so its page has progress and time left. The rest is in [SPEC-dashboard](SPEC-dashboard.md).

## It comes in two parts

1. **First release (0.6):** Chat, proven, and with it runs, carrying on, `Endpoint`, the command line and the coding agent's instructions. Also Preferences and Teacher.
2. **With `rl`:** RightAnswers, Reward, Coding, Tools, on-policy Teacher, evals, sweeps, and the answers in the app.

## How it's built

- Today's `postlab/dojo/` becomes `postlab/training/`. What users need is imported from `postlab` itself, and the recipes from `postlab.recipes`, where the app's own helpers stay.
- One file per recipe, `training/recipes/chat.py` and so on: its settings, and the loop that `recipes copy` hands out.
- It's installed in the **user's** Python with a command from the start page, from inside the app, so nothing has to be on PyPI.
- A run's folder is `rent/runs/<id>/` in PostLab's folder: settings, examples until it's complete, log. Charts are in the app's job folder. No key is in either.
- The app's form stays as it is. Moving it onto Chat is a later decision.

## Testing

- **Every ready recipe** has its proof in `docs/recipes.md`, and a fast test with a tiny model. A test fails if a recipe is marked ready without a proof for each model it's offered with.
- **Copied code:** copied and unchanged, each recipe ends with the same weights as the recipe itself, stopped and carried on included.
- **Names:** a test searches the app's texts, the commands' output, public names, messages and the agent's instructions for outside brands.
- **Data:** a file gives the same examples as the app's form makes of it; every kind of bad line is named with its number.
- **Compatibility:** public names, arguments and settings against the pinned `modal-dojo`, as today, with a list of differences.
- Held-back data changes nothing in training. A run stopped halfway and continued ends with the same weights as one never stopped.

## Success criteria

1. With PostLab installed and a file of conversations, a run starts with the six lines at the top. No key, address, Mac or setting has to be chosen.
2. Swapping only the file starts the next job. Swapping only the model starts it on another model, with that model's settings.
3. Every recipe shown as ready meets the four points of "proven".
4. `postlab recipes copy chat my_chat.py` and `postlab start my_chat.py` give the same weights as the recipe. A changed line in it changes the training.
5. `TrainingRun.from_id` works from another script during a run. The run survives closing the terminal, and carries on after the laptop slept for 10 minutes.
6. No setting is ever ignored silently.
7. With the instructions installed, a coding agent starts a correct run from one sentence.
8. No outside brand is in the product, apart from the exceptions above.

**With part 2:** each RL recipe is proven the same way, and a reward function written for `modal-dojo` works unchanged.

## Boundaries

- **Always:** keep the licence notices of code we took; say what a recipe was proven on.
- **Ask first:** adding a recipe to the list or taking one off; putting the package on PyPI.
- **Never:** mark a recipe ready without its proof; send a scoring function, tool or test to another Mac; copy code that has no licence.

## Out of scope (deferred)

- Saving your own recipe and sharing it with your network: after people use ours, so we know what they change.
- Starting a recipe with a button in the app instead of from code: the form already does this for Chat.
- Ready benchmarks, pictures and sound, sandboxes on other machines.

## Decided on 2026-12-29

1. **Should the first release have only Chat, or Preferences and Teacher too?** All three. One recipe is hardly a list, and these two don't need RL.
2. **May the documentation, outside the app, say in one line that existing Tinker scripts run?** Yes, once, as a fact about compatibility.
3. **Recipes by task or, as in `modal-dojo`, by model?** By task, with the settings for the chosen model filled in. The per-model names work underneath.

## What changed from the first draft

| | |
|---|---|
| **Gone** | The second shelf (nine ready programs and their commands), and with it task R0; outside names everywhere in the product |
| **New** | Recipes named by what they do; what "proven" means; a file from your Mac as data; held-back data by default; `recipes copy` and `postlab start`; address and key found by themselves |
| **Stays, already built** | Runs, checkpoints, carrying on, `Endpoint`, the command line, dataset classes, settings, and the fine-tuning loop that becomes Chat |
