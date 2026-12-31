"""Learns to answer like your examples. Copy it, and change anything.

    postlab start chat.py my-chats.jsonl

One example per line:

    {"prompt": "…", "completion": "…"}
    {"messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}

A tenth is held back, to check on what it never saw. If it's cut off, start it again with the same
command: it goes on after the last state it saved.
"""

import argparse
import json
import os
import random
from pathlib import Path

import tinker

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
p.add_argument("data", type=Path)
p.add_argument("--model", default="Qwen/Qwen3-0.6B")
p.add_argument("--passes", type=int, default=2, help="how often it sees each example")
p.add_argument("--steps", type=int, help="instead of whole passes")
p.add_argument("--batch", type=int, default=4, help="examples in a step")
p.add_argument("--learning-rate", type=float, default=1e-4)
p.add_argument("--rank", type=int, default=32, help="how much the adapter can hold")
p.add_argument("--save-every", type=int, default=10, help="steps")
p.add_argument("--state", type=Path, help="where it writes how far it is")
args = p.parse_args()
state_file = args.state or args.data.with_suffix(".state.json")


def read(line):
    row = json.loads(line)
    if "messages" in row:
        return row["messages"]
    roles = {"user": row["prompt"], "assistant": row["completion"]}
    return [{"role": role, "content": content} for role, content in roles.items()]


def as_tokens(messages, **kw):
    return tokenizer.apply_chat_template(messages, tokenize=True, return_dict=False, **kw)


def examples(messages):
    """One for each answer in the chat. Each token learns the next one; only the answer's count."""
    for i, message in enumerate(messages):
        if message["role"] != "assistant":
            continue
        asked = as_tokens(messages[:i], add_generation_prompt=True)
        tokens = as_tokens(messages[: i + 1])
        if tokens[: len(asked)] != asked:
            raise SystemExit(f"{args.model} writes chats in a way that this script can't split.")
        yield tinker.Datum(
            model_input=tinker.ModelInput.from_ints(tokens[:-1]),
            loss_fn_inputs={
                "target_tokens": tokens[1:],
                "weights": [0.0] * (len(asked) - 1) + [1.0] * (len(tokens) - len(asked)),
            },
        )


def loss_per_token(output, data):
    return output.metrics["loss:sum"] / sum(sum(d.loss_fn_inputs["weights"].data) for d in data)


def check():
    """The loss on the examples that it's never trained on."""
    if held_back:
        output = trainer.forward(held_back, "cross_entropy").result()
        print(f"held back: loss {loss_per_token(output, held_back):.3f}", flush=True)


chats = [read(line) for line in args.data.read_text("utf-8").split("\n") if line.strip()]
random.Random(0).shuffle(chats)
some = min(len(chats) // 10, 100)
answers = sum(message["role"] == "assistant" for chat in chats[some:] for message in chat)
steps = args.steps or max(1, args.passes * answers // args.batch)
passes = steps * args.batch // answers + 1
order = [i for n in range(passes) for i in random.Random(n).sample(range(answers), answers)]

service = tinker.ServiceClient(base_url=os.environ["TINKER_BASE_URL"])  # from postlab start
saved = json.loads(state_file.read_text()) if state_file.exists() else {"step": 0}
shown = {"step": str(saved["step"]), "steps": str(steps)}  # on the run's page
if saved["step"]:
    print(f"Going on after step {saved['step']} ({state_file})", flush=True)
    trainer = service.create_training_client_from_state_with_optimizer(
        saved["path"], user_metadata=shown
    ).result()
else:
    trainer = service.create_lora_training_client(
        args.model, rank=args.rank, seed=0, user_metadata=shown
    ).result()
tokenizer = trainer.get_tokenizer()
held_back = [example for chat in chats[:some] for example in examples(chat)]
data = [example for chat in chats[some:] for example in examples(chat)]

if not saved["step"]:
    check()
for step in range(saved["step"] + 1, steps + 1):
    batch = [data[i] for i in order[(step - 1) * args.batch : step * args.batch]]
    learned = trainer.forward_backward(batch, "cross_entropy")
    trainer.optim_step(tinker.AdamParams(learning_rate=args.learning_rate)).result()
    print(f"step {step} of {steps}: loss {loss_per_token(learned.result(), batch):.3f}", flush=True)
    if step % args.save_every == 0 or step == steps:
        path = trainer.save_state(f"step-{step}").result().path
        state_file.write_text(json.dumps({"step": step, "path": path}))
check()
print("Done:", trainer.save_weights_for_sampler("final").result().path)
state_file.unlink()  # the next start is a new run
