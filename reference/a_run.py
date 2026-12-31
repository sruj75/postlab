"""An ordinary Tinker script, for any server: it knows nothing of PostLab. It learns grade-school
maths (GSM8K, MIT licence) for some steps and writes down each one. Then it checks two things:

- how far the likelihoods that came with an answer are from those that training sees for it;
- that a saved state goes on exactly: the same next step, before and after loading it.

    postlab start reference/a_run.py OUT [--steps 30]
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

import tinker
from datasets import load_dataset

p = argparse.ArgumentParser()
p.add_argument("out", type=Path)
p.add_argument("--model", default="Qwen/Qwen3-0.6B")
p.add_argument("--steps", type=int, default=30)
p.add_argument("--examples", type=int, default=16)
p.add_argument("--rank", type=int, default=16)
p.add_argument("--learning-rate", type=float, default=1e-4)
p.add_argument("--seed", type=int, default=0)
args = p.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
ADAM = {"learning_rate": args.learning_rate, "beta1": 0.9, "beta2": 0.95, "eps": 1e-8}


def there(made):
    """Older versions of the library give the client at once, newer ones a future of it."""
    return made.result() if hasattr(made, "result") else made


service = tinker.ServiceClient()
client = there(service.create_lora_training_client(args.model, rank=args.rank, seed=args.seed))
words = client.get_tokenizer()


def example(row):
    ask = words.encode(f"Question: {row['question']}\nAnswer:")
    said = words.encode(f" {row['answer']}") + [words.eos_token_id]
    return ask + said, len(ask)


def datum(tokens, asked):
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={
            "target_tokens": tokens[1:],
            "weights": [0.0] * (asked - 1) + [1.0] * (len(tokens) - asked),
        },
    )


def step(client, batch):
    """The loss per token that it learns from, before the step."""
    did = client.forward_backward([datum(*one) for one in batch], "cross_entropy")
    client.optim_step(tinker.AdamParams(**ADAM)).result()
    return did.result().metrics["loss:sum"] / sum(len(t) - n for t, n in batch)


rows = load_dataset("openai/gsm8k", "main", split="train").shuffle(seed=args.seed)
count = args.steps * args.examples
data = [example(row) for row in rows.select(range(count + args.examples))]
batches = [data[i : i + args.examples] for i in range(0, len(data), args.examples)]

# For a trainer without PostLab: the same tokens, and the same weights to begin with.
settings = {**ADAM, "model": args.model, "rank": args.rank}
(args.out / "data.json").write_text(json.dumps({"settings": settings, "batches": batches[:-1]}))
path = client.save_weights_external("start").result().path
(args.out / "start").mkdir(exist_ok=True)
rest = service.create_rest_client()
for name, url in rest.get_external_weights_urls(path).result().urls.items():
    urllib.request.urlretrieve(url, args.out / "start" / name)

with (args.out / "steps.jsonl").open("w") as f:
    for number, batch in enumerate(batches[:-1], 1):
        began = time.monotonic()
        loss = step(client, batch)
        seconds = time.monotonic() - began
        print(json.dumps({"step": number, "loss": loss, "seconds": round(seconds, 3)}), file=f)
        f.flush()

sampler = there(client.save_weights_and_get_sampling_client())
params = tinker.SamplingParams(max_tokens=48, seed=1, temperature=1.0)
asks = [tokens[:n] for tokens, n in batches[-1][:4]]
said = [sampler.sample(tinker.ModelInput.from_ints(ask), 2, params) for ask in asks]
whole = [(ask, one) for ask, s in zip(asks, said, strict=True) for one in s.result().sequences]
seen = client.forward([datum(a + list(s.tokens), len(a)) for a, s in whole], "cross_entropy")
apart = [
    abs(x - y)
    for (ask, one), out in zip(whole, seen.result().loss_fn_outputs, strict=True)
    for x, y in zip(one.logprobs, out["logprobs"].tolist()[len(ask) - 1 :], strict=True)
]

state = client.save_state("probe").result().path
twice = [step(client, batches[-1]), step(client, batches[-1])]
again = there(service.create_training_client_from_state_with_optimizer(state))
after = [step(again, batches[-1]), step(again, batches[-1])]
found = {
    "tinker": tinker.__version__,
    **settings,
    "seed": args.seed,
    "examples": args.examples,
    "answers": {"tokens": len(apart), "mean": sum(apart) / len(apart), "most": max(apart)},
    # The second step shows whether the optimizer's memory came along.
    "state": {"went_on": twice, "loaded": after},
}
(args.out / "about.json").write_text(json.dumps(found, indent=1))
print(json.dumps(found, indent=1))
