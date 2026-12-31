---
name: postlab
description: >-
  Train small open models on the Macs of the user's friends with PostLab: from a proven recipe and
  the user's data, or with a training loop of their own. Also for checking on a PostLab run, reading
  its logs, carrying it on, or asking the trained model.
---

# Training with PostLab

PostLab runs training on the Macs in the user's network. The script, the data and the loop stay on
this Mac; only tokens and numbers go to the others. PostLab picks the Macs and splits up the work, so
never choose hardware or parallelism.

## Before the first run

1. PostLab (the app) must be open. `postlab open` opens it. Scripts find it by themselves; there's no
   key to copy.
2. See which models fit a Mac that's online now:

   ```python
   from postlab import RestClient

   for m in RestClient().get_server_capabilities().result().supported_models:
       print(m.model_name)
   ```

   An empty list means that no Mac is online. Say so; don't try other models.

## Use a recipe

A recipe is a proven way to train. `postlab recipes list` has all of them, with the data each takes.
Pick one by what the user wants to change in the model, and use it as it is first.

```python
from postlab import TrainConfig, recipes

run = TrainConfig(
    model="Qwen/Qwen3-0.6B",
    dataset="support-chats.jsonl",
    recipe=recipes.Chat(),
).launch()
print(run.training_run_id)
```

- The data is a `.jsonl` file with one example on each line. For `Chat` that's
  `{"messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}` or
  `{"prompt": "…", "completion": "…"}`. If the user's data looks different, write a new file and leave
  theirs alone. Show the user one line of it before training.
- For `Preferences` each line is `{"prompt": "…", "better": "…", "worse": "…"}`. `eval/better` is how
  often the held-back better answer is the likelier one.
- For `Teacher` each line is `{"prompt": "…"}`: only questions. `recipes.Teacher(prompt="…")` teaches
  the model to do without a long prompt, and `teacher="…"` names a stronger model that answers. It has
  to fit a Mac too. The answers come one after another first, so training starts later.
- For `RightAnswers` each line is `{"question": "…", "answer": "…"}`: the model tries, and learns from
  what was right. `recipes.Reward(reward=my_reward)` scores with the user's own function
  `my_reward(args, sample, **kwargs)`, which gives a number and has `sample.response` and
  `sample.label`. It must be at the top of the script's file. For both, `eval/reward` on held-back
  questions says whether it learned, and `reward` jumps about from step to step. Read some of the
  answers on the run's page too: a model finds ways to a high reward that nobody wanted.
- For a dataset on Hugging Face use `HuggingFaceDataset("owner/name", hf_split="train[:1000]",
  input_column="messages", input_format="messages")`.
- A tenth of the examples is held back (at most 100, none if there are fewer than 20) to check on. A
  falling training loss alone doesn't show that the model learned; `eval/loss` does. Take out rows that
  are there twice first, or it looks better than it is.
- Leave settings out at first. They go into the recipe: `recipes.Chat(num_epoch=3)`. The usual ones are
  `num_epoch` (1), `lr` (1e-4), `global_batch_size` (4) and `lora_rank` (32). One pass over fewer than
  about 200 examples is rarely enough: compare more passes by `eval/loss`.
- `eval/loss` is measured at the start and the end. `eval_interval=10` does it every 10 steps too, and
  shows when more training stops helping.
- Examples longer than the Macs online now can take (2,048 tokens or more: `max_context_length` above)
  are left out, and the log says how many.
- `launch()` returns at once and prints which settings do nothing. Tell the user about those.

## Change how it trains

When settings aren't enough, take the recipe's code:

```
postlab recipes copy chat my_chat.py
postlab start my_chat.py
```

The file has the loop, the loss and the order of the data, and does the same as the recipe until it's
changed. Saving and carrying on after a break stay PostLab's work.

For full control write the loop from nothing with `ServiceClient` from `postlab`: training clients
with `forward_backward`, `optim_step`, `forward`, `save_state` and sampling. `postlab start script.py`
runs it.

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
from postlab import Endpoint, TrainingRun

run = TrainingRun.from_id("<run id>").wait()
endpoint = Endpoint.launch(run.model)
print(endpoint.chat([{"role": "user", "content": "Hello"}])["content"])
endpoint.stop()
```

`run.model` is the model with its latest checkpoint. The trained adapter itself comes to this Mac when the run ends and stays: **Save adapter…** on the run's page in the
app puts it where the user wants it. `Endpoint` works while a run is going too. Ask the
untrained model the same questions (`Endpoint.launch("Qwen/Qwen3-0.6B")`) and show both.

## When it fails

Read `error` from `postlab run get <run id>` and tell the user in its words. "No Mac" isn't fixed by
trying again at once. A run that waits for a Mac goes on by itself when one is free, and so does one whose
Mac left: don't start it again. Don't stop a run that you didn't start without asking.
