---
name: postlab
description: >-
  Fine-tune small open models on the Macs of the user's friends with PostLab, using ready-made
  recipes (postlab.dojo, the same interface as Modal Dojo) or the user's own Tinker code. Also for
  checking on a PostLab run, reading its logs, carrying it on, or asking the trained model.
---

# Training with PostLab

PostLab runs training on the Macs in the user's network. The script, the data and the loop stay on
this Mac; only tokens and numbers go to the others. PostLab picks the Macs and splits up the work, so
never choose hardware or parallelism.

## Before the first run

1. PostLab (the app) must be open. `postlab open` opens it.
2. `TINKER_BASE_URL` and `TINKER_API_KEY` must be set. If they aren't, ask the user to copy them from
   PostLab's start page. Never print the key or write it into a file.
3. See which models fit a Mac that's online now:

   ```python
   import tinker

   for m in tinker.ServiceClient().get_server_capabilities().supported_models:
       print(m.model_name)
   ```

   An empty list means that no Mac is online. Say so; don't try other models.

## A ready-made run

```python
from postlab.dojo import HuggingFaceDataset, Qwen3_0_6B, Qwen3_0_6B_Recipe, TrainConfig

data = dict(input_column="messages", input_format="messages")
config = TrainConfig(
    model=Qwen3_0_6B(),
    dataset=HuggingFaceDataset("HuggingFaceH4/no_robots", hf_split="train[:900]", **data),
    eval_dataset=HuggingFaceDataset("HuggingFaceH4/no_robots", hf_split="train[900:1000]", **data),
    recipe=Qwen3_0_6B_Recipe(loss_type="sft_loss", num_epoch=1),
)
run = config.launch()
print(run.training_run_id)
```

- `loss_type="sft_loss"` is needed: RL (`"policy_loss"`) isn't in PostLab yet.
- Models: `Qwen3_0_6B`, `Qwen3_1_7B`, `Qwen3_4B`, `Qwen3_4B_Instruct_2507`, `Qwen3_8B`,
  `Llama3_2_1B_Instruct`, `Llama3_2_3B_Instruct`, `Llama3_1_8B_Instruct`. Each has a `…_Recipe`.
- Look at one row of the dataset first. For chats use `input_format="messages"`. For a question and an
  answer in two columns use `input_column=…, output_column=…`, and `prompt_template="…{input}…"` if the
  question needs words around it. For anything else subclass `DatasetConfig` with `rows()`,
  `input_key()` and `label_key()`.
- Always set an `eval_dataset` that isn't in the training data. A falling training loss alone doesn't
  show that the model learned.
- Start small: a few hundred examples and one epoch. Then `num_epoch`, `lr` (default 1e-4),
  `global_batch_size` (default 4), `lora_rank` (default 32).
- Examples longer than 2,048 tokens are left out, and the log says how many.
- `launch()` returns at once and prints which settings do nothing. Tell the user about those.

## Watching it

```
postlab run list
postlab run get <run id> --json
postlab run logs <run id> --tail 50
postlab run logs -f <run id>
postlab run stop <run id>
postlab run resume <run id>
```

`get --json` has `status`, `current_step`, `total_steps`, `metrics` (`loss`, `eval/loss`) and `error`.
The run goes on when the terminal closes and carries on after the Mac slept. After a restart of this
Mac use `postlab run resume`. Saved states are kept for 24 hours.

## Asking the trained model

```python
from postlab.dojo import Endpoint, TrainingRun

run = TrainingRun.from_id("<run id>").wait()
endpoint = Endpoint.launch(run.model)
print(endpoint.chat([{"role": "user", "content": "Hello"}])["content"])
endpoint.stop()
```

`run.model` is the model with its latest checkpoint. It only works while no run is going. Ask the
untrained model the same questions (`Endpoint.launch("Qwen/Qwen3-0.6B")`) and show both.

## Full control

For your own loop, loss or data order, write Tinker code with the official `tinker` package. It works
unchanged with the same two variables; its docs are at https://tinker-docs.thinkingmachines.ai. Tinker's
cookbook runs too:

```
python -m tinker_cookbook.recipes.chat_sl.train model_name=Qwen/Qwen3-4B-Instruct-2507 max_length=2048 log_path=~/tinker-runs/my-first
```

## When it fails

Read `error` from `postlab run get <run id>` and tell the user in its words. "No Mac" and "One run at a
time" aren't fixed by trying again at once. Don't start a second run to get around the first, and don't
stop a run that you didn't start without asking.
