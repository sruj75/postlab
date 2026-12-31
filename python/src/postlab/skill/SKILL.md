---
name: postlab
description: >-
  Train small open models on the Macs of the user's friends with PostLab, from the user's data or
  with a training loop of their own. Also for carrying on a run that was cut off, or asking the
  trained model.
---

# Training with PostLab

PostLab runs training on the Macs of the people the user is connected with. The script, the data and
the loop stay on this Mac; only tokens and numbers go to the others. PostLab picks the Macs and splits
up the work, so never choose hardware or parallelism.

Those Macs belong to other people, who could read the examples while they train. If the user's data
looks private, say so before the first run.

## Before the first run

1. PostLab (the app) must be open. `postlab open` opens it.
2. Start every script with `postlab start my_script.py`, also the short ones on this page. It tells the
   script where PostLab is; there's no key to copy. Plain `python` could send the user's data elsewhere.
3. See which models fit a Mac that's online now:

   ```python
   import os

   import tinker

   client = tinker.RestClient(base_url=os.environ["TINKER_BASE_URL"])
   for m in client.get_server_capabilities().result().supported_models:
       print(m.model_name, m.max_context_length)
   ```

   An empty list means that no Mac is online. Say so; don't try other models.

## Start from a script

Two whole scripts are beside this file. Copy the one that fits into the user's project, and use it as
it is first.

- **`chat.py`: answer like the user's examples.** `postlab start chat.py support-chats.jsonl`.
  Each line of the file is `{"prompt": "…", "completion": "…"}` or
  `{"messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}`.
- **`maths.py`: get answers right.** `postlab start maths.py questions.jsonl`. Each line is
  `{"question": "…", "answer": "84"}`. The model tries each question several times and learns from what
  was right. For anything else than numbers, change `reward`: it gets the answer's text and gives a
  number, more is better. It runs on this Mac.

`--help` lists their settings. What matters:

- If the user's data looks different, write a new file and leave theirs alone. Show the user one line
  of it before training. Take out rows that are there twice, or the check looks better than it is.
- A tenth of the examples is held back, and the script prints how good the model is on them before and
  after. A falling training loss alone doesn't show that the model learned; `held back` does.
- Leave the settings as they are at first. One pass over fewer than about 200 examples is rarely
  enough: compare more `--passes` by `held back`.
- An example longer than a Mac has room for (`max_context_length` above, at least 2,048 tokens) is
  refused with its number. It's never cut short.
- When learning from answers, read some of them on the run's page: a model finds ways to a high reward
  that nobody wanted.

## Change how it trains

Change the script. It has the loop, the loss and the order of the data, and calls PostLab for the rest:
`forward_backward`, `optim_step`, `forward`, `save_state`, `save_weights_for_sampler` and sampling.
`postlab.log(reward=0.4)` puts any number of its own on the run's page.

## While it runs

A run lives as long as its script, so keep the script going: in the background, with its output in a
file. The app shows the same run live, under Jobs.

- **It waits for a Mac, or its Mac left:** the script goes on by itself when one is free. Don't start
  it again.
- **The script was cut off:** start it again with the same command. Both scripts save as they go, and go
  on after the last state.
- **It ended with an error:** tell the user in its words. "No Mac" isn't fixed by trying again at once.
  What each sentence means and what to do: https://github.com/sruj75/postlab/blob/main/docs/help.md
- Don't stop a run that you didn't start without asking.

## Asking the trained model

The script ends with `Done:` and the model's path. Ask it, and the untrained model the same:

```python
import os

import tinker

client = tinker.ServiceClient(base_url=os.environ["TINKER_BASE_URL"])
for sampler in (
    client.create_sampling_client(model_path="tinker://…").result(),
    client.create_sampling_client(base_model="Qwen/Qwen3-0.6B").result(),
):
    tokenizer = sampler.get_tokenizer()
    chat = [{"role": "user", "content": "Hello"}]
    asked = tokenizer.apply_chat_template(chat, add_generation_prompt=True, return_dict=False)
    params = tinker.SamplingParams(max_tokens=200)
    answer = sampler.sample(tinker.ModelInput.from_ints(asked), 1, params).result().sequences[0]
    print(tokenizer.decode(answer.tokens, skip_special_tokens=True))
```

The adapter itself comes to this Mac when the run ends: **Save adapter…** on the run's page in the app
puts it where the user wants it.
