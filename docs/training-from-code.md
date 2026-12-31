# Training from code

Your script runs on your Mac. The heavy work happens on a friend's Mac, and the PostLab app shows it live. Your code and your
data files stay with you: the friend's Mac gets the training examples as numbers (tokens), never your script.

Scripts written for the `tinker` SDK run unchanged.

## Before you start

1. Open PostLab and leave it open. **Network** must show at least one idle Mac. If you aren't connected with anyone yet, press **Copy invite link**
   there and send it to a friend: they press it, and you're connected.
2. Install PostLab for your Python (3.11 or later): copy the command from **Start** in the app.

Scripts find PostLab by themselves. There's no key to copy.

## With a recipe

A recipe is a proven way to train. You bring the data.

```python
from postlab import TrainConfig, recipes

run = TrainConfig(
    model="Qwen/Qwen3-0.6B",
    dataset="my-chats.jsonl",
    recipe=recipes.Chat(),
).launch()
```

One example per line in `my-chats.jsonl`:

```json
{"prompt": "Where is my order?", "completion": "Let me look that up for you."}
```

A tenth of the examples, at most 100, is held back to check the model on data it hasn't seen.

`launch()` returns at once and the run goes on by itself: you can close the terminal, but PostLab must stay open. If the run is
cut off, press **Continue** on its page, or use the command below.

```sh
postlab recipes list               # what there is, and on which models it's proven
postlab run list                   # every run on this Mac
postlab run logs -f calm-lark-…    # what a run prints, live
postlab run resume calm-lark-…     # carry on with one that was cut off
postlab run stop calm-lark-…
```

How recipes are proven, and with what results: [recipes](recipes.md).

## Learning from its own answers

With `RightAnswers` the model tries each question several times, and learns from the tries that were right. With `Reward` your own function says how good a try was. It
runs on your Mac, like everything else of yours.

```python
from postlab import TrainConfig, recipes


def my_reward(args, sample, **kwargs):
    return -len(sample.response)  # any number: more is better


run = TrainConfig(
    model="Qwen/Qwen3-0.6B",
    dataset="my-questions.jsonl",
    recipe=recipes.Reward(reward=my_reward),
).launch()
```

A line of the file is `{"question": "…", "answer": "84"}`. `Reward` also takes questions without an answer; if there's one, your function finds it as `sample.label`.

Writing answers takes most of the time, so every idle Mac that has room for the model writes some of them. The run's page shows who wrote how many, and what they
wrote. For more than 512 tokens an answer, set `rollout_max_response_len`.

## When you need more control

Take the recipe's own code and change anything in it:

```sh
postlab recipes copy chat my_chat.py
postlab start my_chat.py
```

Unchanged, it trains to the same weights as the recipe.

## Your own script

```python
import json

from postlab import ServiceClient, types

client = ServiceClient()
trainer = client.create_lora_training_client(base_model="Qwen/Qwen3-0.6B", rank=16).result()
tokenizer = trainer.get_tokenizer()


def example(line):
    row = json.loads(line)
    prompt = tokenizer.encode(f"Q: {row['prompt']}\nA:")
    answer = tokenizer.encode(f" {row['completion']}\n")
    tokens = prompt + answer
    return types.Datum(
        model_input=types.ModelInput.from_ints(tokens[:-1]),
        # Each word learns to be the next one; only the answer's words count.
        loss_fn_inputs={
            "target_tokens": tokens[1:],
            "weights": [0.0] * (len(prompt) - 1) + [1.0] * len(answer),
        },
    )


examples = [example(line) for line in open("my-chats.jsonl")]
for start in range(0, len(examples), 4):
    step = trainer.forward_backward(examples[start : start + 4], "cross_entropy")
    trainer.optim_step(types.AdamParams(learning_rate=1e-4))
    print(step.result().metrics)
trainer.save_weights_for_sampler("mine").result()
```

`postlab start my_script.py` runs a script that says `import tinker`. One that says `import postlab` also runs with plain `python`.

A script's own run lives as long as the script: when it ends or crashes, the run ends within 2 seconds. To go on later, save with
`save_state` and start from that path with `create_training_client_from_state_with_optimizer`.

## Asking a saved model

Any program that speaks one of the two usual chat interfaces can ask a saved model, or an untrained one. Nothing has to be trained for it: an idle Mac of a connection answers, and is
free again after 5 minutes without a question. A run of yours that needs the Mac gets it sooner.

```python
import os

import openai  # start it with: postlab start my_questions.py

client = openai.OpenAI(base_url=os.environ["TINKER_BASE_URL"] + "/v1", api_key=os.environ["TINKER_API_KEY"])
answer = client.chat.completions.create(
    model="tinker://…/sampler_weights/mine",  # what save_weights_for_sampler gave as .path, or a model's name
    messages=[{"role": "user", "content": "Hello"}],
)
```

- It's `/v1/chat/completions` or `/v1/messages`, on this Mac only, whole or in pieces (`stream`). `/v1/models` lists what you can ask.
- What it can't do is refused and never left out: pictures, `logprobs`, and tools in `/v1/messages`.
- `postlab start PROGRAM` starts any program with `TINKER_BASE_URL` and `TINKER_API_KEY` set, a script or a command. So the SDK's own command works too, for looking after saved states:
  `postlab start tinker checkpoint list`, and `info`, `download`, `set-ttl`, `delete`.

## Long examples

Every Mac takes examples of 2,048 tokens. How much longer they can be depends on the memory of the Macs online now, since a run may go on at any of them:
`get_server_capabilities()` says it per model, as `max_context_length`. A longer example is refused with its number and its length, and never cut short. Recipes leave it out, and the log
says how many. On Qwen 3 0.6B an example of 4,096 tokens took 0.94 GB beside the model, and one of 2,048 took 0.47 GB (M2, 2026-12-30).

## Several runs, and Macs that leave

Start as many runs as you like: each gets a Mac of its own, and the ones that find none wait until a Mac is free. When a friend closes their Mac, its run waits 2 minutes for
it and then goes on at another one, with the same numbers. Your script does nothing for this; its next call only takes longer. The run's page says where it is and why.

## A model that's too big for one Mac

Your script stays the same. Several Macs then hold a part of the model each, and the run's page says which. If your connections' Macs aren't enough together but would be with yours,
the run's page asks first: **Use this Mac too**. That needs **Share this Mac** to be on, and your Mac is slow to use meanwhile. A run that waits for free memory begins by itself.

## Where things are

- **The adapter** comes to your Mac when the run ends: **Save adapter…** on the run's page. It's in PEFT's format.
- **Saved states** are copied to your Mac, so a script can go on from them on any Mac. On the friend's Mac they stay for 24 hours; **Finish** deletes them sooner.

## What doesn't work yet

These answer at once with "PostLab doesn't support … yet":

- Images, and top-k logprobs
- One sampled answer over 4,096 tokens (a chat's answer can be longer)
- Asking a model that has room on no single Mac. Training it works: several Macs hold a part each. [Which models we've tested](models.md)
