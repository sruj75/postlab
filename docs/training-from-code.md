# Training from code

Your script runs on your Mac. The heavy work happens on a friend's Mac, and the PostLab app shows it live. Your code and your
data files stay with you: the friend's Mac gets the training examples as numbers (tokens), never your script.

Scripts written for the `tinker` SDK run unchanged.

## Before you start

1. Open PostLab and leave it open. **Network** must show at least one idle Mac. If you aren't connected with anyone yet, copy your link there
   and send it to a friend: they press it, and you're connected.
2. Install PostLab for your Python (3.11 or later): copy the command from **Start** in the app.

`postlab start` tells your script where PostLab is. There's no key to copy. If they don't find each other, or a run doesn't start: [if something goes wrong](help.md).

## Start from a script

There are two, on **Start** in the app and in [examples/](../examples). Copy one, keep it, and change anything: the loop, the loss and the order of the data are all in it.

**`chat.py` learns to answer like your examples.** One example per line in `my-chats.jsonl`:

```json
{"prompt": "Where is my order?", "completion": "Let me look that up for you."}
```

or a whole chat: `{"messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}`.

```sh
postlab start chat.py my-chats.jsonl
```

**`maths.py` learns from its own answers.** The model tries each question several times, and learns from the tries that were right. Without a file it takes public maths questions (GSM8K).

```sh
postlab start maths.py my-questions.jsonl     # {"question": "…", "answer": "84"}
```

To reward something else, change `reward` in the file. It gets the answer's text and gives a number, more is better. It runs on your Mac, like everything else of yours.
Writing answers takes most of the time, so every idle Mac that has room for the model writes some of them. The run's page shows who wrote how many, and what they wrote.

**Both:**

- Hold back a tenth of the examples, at most 100, and say how good the model is on them before and after.
- Save as they go. If one is cut off, start it again with the same command: it goes on after its last state, with the same numbers as if nothing had happened.
- `--help` lists the settings, such as `--model`, `--passes`, `--steps` and `--learning-rate`.

**Tried** with Qwen 3 0.6B (M2, 8 GB, 2026-12-31): `chat.py` on 160 short chats from `HuggingFaceH4/no_robots`, 40 steps: the held-back loss went from 3.50 to 2.31, and to the same 2.31 when it was killed on the
way and started again.

A coding agent can do all of this. Once per project: `postlab skills install`. Then ask it: "Use PostLab to train Qwen 3 0.6B on support-chats.jsonl so it answers like our support team."

## Your own script

The whole of it, as short as it gets:

```python
import json
import os

import tinker
from tinker import types

client = tinker.ServiceClient(base_url=os.environ["TINKER_BASE_URL"])  # from postlab start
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

Start it with `postlab start my_script.py`. With plain `python` it stops with `KeyError: 'TINKER_BASE_URL'`, and sends nothing.

A script that says only `tinker.ServiceClient()` works too, but always start it with `postlab start`: with plain `python` it goes to Tinker's own service if you have an account there, and your examples with it.

A run lives as long as its script: when it ends or crashes, the run ends within 2 seconds. To go on later, save with `save_state` and start from that path:

| | Weights | Optimizer's memory |
|---|---|---|
| `create_training_client_from_state_with_optimizer`: the same training goes on | Kept | Kept |
| `create_training_client_from_state`: a second stage, such as harder data | Kept | Fresh |

Two things put more on the run's page: `postlab.log(reward=0.4)` shows any number of your own, and `user_metadata={"steps": "40"}` when you create the training client gives it "Step 5 of 40" and the time left.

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
`get_server_capabilities()` says it per model, as `max_context_length`. A longer example is refused with its number and its length, and never cut short. On Qwen 3 0.6B an example of 4,096 tokens took 0.94 GB beside the model, and one of 2,048 took 0.47 GB (M2, 2026-12-30).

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
