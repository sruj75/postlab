"""Learns from its own answers: tries each question several times, and learns from what was right.

    postlab start maths.py                       # grade-school maths (GSM8K, MIT licence)
    postlab start maths.py my-questions.jsonl    # yours

One question per line: {"question": "…", "answer": "84"}. To reward something else, change
``reward``: it runs on your Mac, like the rest of this file. If it's cut off, start it again with
the same command: it goes on after the last state it saved.
"""

import argparse
import json
import os
import random
import re
from pathlib import Path
from statistics import mean

import tinker

import postlab

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
p.add_argument("data", type=Path, nargs="?")
p.add_argument("--model", default="Qwen/Qwen3-0.6B")
p.add_argument("--steps", type=int, default=50)
p.add_argument("--questions", type=int, default=16, help="in a step")
p.add_argument("--tries", type=int, default=8, help="at each question")
p.add_argument("--tokens", type=int, default=512, help="the longest answer")
p.add_argument("--learning-rate", type=float, default=1e-4)
p.add_argument("--rank", type=int, default=32)
p.add_argument("--held-back", type=int, default=100, help="questions to check on, at most a tenth")
p.add_argument("--save-every", type=int, default=5, help="steps")
p.add_argument("--state", type=Path, default=Path("maths.state.json"), help="how far it is")
args = p.parse_args()

ASK = "\n\nPut your final answer in \\boxed{}."
NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def reward(answer, right):
    """1 if the last number in the box is the right one."""
    _, box, rest = answer.rpartition("\\boxed{")
    said = NUMBER.findall(rest.partition("}")[0]) if box else []
    wanted = NUMBER.findall(right.rpartition("####")[2])
    return float(bool(said and wanted) and number(said[-1]) == number(wanted[-1]))


def number(text):
    return float(text.replace(",", ""))


def ask(row):
    messages = [{"role": "user", "content": row["question"] + ASK}]
    return tokenizer.apply_chat_template(
        messages,
        add_generation_prompt=True,
        tokenize=True,
        return_dict=False,
        enable_thinking=False,
    )


def write(rows, tries, seed, **kw):
    """Its answers to each question, with their rewards. Every idle Mac writes some of them."""
    sampler = trainer.save_weights_and_get_sampling_client().result()
    asked = [ask(row) for row in rows]
    params = tinker.SamplingParams(max_tokens=args.tokens, seed=seed, **kw)
    writing = [sampler.sample(tinker.ModelInput.from_ints(q), tries, params) for q in asked]
    for row, question, answers in zip(rows, asked, writing, strict=True):
        answers = answers.result().sequences
        texts = [tokenizer.decode(a.tokens, skip_special_tokens=True) for a in answers]
        yield question, answers, [reward(text, row["answer"]) for text in texts]


def learn_from(question, answer, push):
    """``push``: more than 0 makes this answer likelier, less than 0 the opposite."""
    tokens, before = question + list(answer.tokens), len(question) - 1
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={
            "target_tokens": tokens[1:],
            "logprobs": [0.0] * before + list(answer.logprobs),
            "advantages": [0.0] * before + [push] * len(answer.tokens),
        },
    )


def check():
    """How many of the questions it never learns from it gets right."""
    if held_back:
        right = [r for *_, rewards in write(held_back, 1, seed=0, temperature=0.0) for r in rewards]
        postlab.log({"eval/reward": mean(right)})  # beside the reward, on the run's page
        print(f"held back: {mean(right):.1%} of {len(held_back)} right", flush=True)


service = tinker.ServiceClient(base_url=os.environ["TINKER_BASE_URL"])  # from postlab start
saved = json.loads(args.state.read_text()) if args.state.exists() else {"step": 0}
shown = {"step": str(saved["step"]), "steps": str(args.steps)}  # on the run's page
if saved["step"]:
    print(f"Going on after step {saved['step']} ({args.state})", flush=True)
    trainer = service.create_training_client_from_state_with_optimizer(
        saved["path"], user_metadata=shown
    ).result()
else:
    trainer = service.create_lora_training_client(
        args.model, rank=args.rank, seed=0, user_metadata=shown
    ).result()
tokenizer = trainer.get_tokenizer()

if args.data:
    rows = [json.loads(line) for line in args.data.read_text("utf-8").split("\n") if line.strip()]
else:
    from datasets import load_dataset

    rows = list(load_dataset("openai/gsm8k", "main", split="train"))
random.Random(0).shuffle(rows)
some = min(len(rows) // 10, args.held_back)
held_back, rows = rows[:some], rows[some:]

if not saved["step"]:
    check()
for step in range(saved["step"] + 1, args.steps + 1):
    picked = random.Random(step).sample(rows, min(args.questions, len(rows)))
    learn, all_rewards = [], []
    for question, answers, rewards in write(picked, args.tries, seed=step):
        all_rewards += rewards
        for answer, r in zip(answers, rewards, strict=True):
            if push := r - mean(rewards):  # better or worse than its other tries
                learn.append(learn_from(question, answer, push / len(answer.tokens)))
    if learn:  # if all tries were equally good, there's nothing to learn from
        learned = trainer.forward_backward(learn, "importance_sampling")
        trainer.optim_step(tinker.AdamParams(learning_rate=args.learning_rate)).result()
        learned.result()
    postlab.log(reward=mean(all_rewards))  # on the run's page
    print(f"step {step} of {args.steps}: {mean(all_rewards):.1%} right", flush=True)
    if step % args.save_every == 0 or step == args.steps:
        path = trainer.save_state(f"step-{step}").result().path
        args.state.write_text(json.dumps({"step": step, "path": path}))
check()
print("Done:", trainer.save_weights_for_sampler("final").result().path)
args.state.unlink()  # the next start is a new run
