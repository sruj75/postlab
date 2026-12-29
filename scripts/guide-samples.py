"""The samples of modal-dojo's guide "Training", with only the import changed, on a real model:

    cd python && .venv/bin/python ../scripts/one-mac.py ../scripts/guide-samples.py

What the guide leaves to you (the model, the data, the recipe) is at the top. It waits less between
looks. (SPEC-ready-runs)
"""

import re
import time

from postlab import (
    Endpoint,
    HuggingFaceDataset,
    Qwen3_0_6B,
    Qwen3_0_6B_Recipe,
    TrainConfig,
    TrainingRun,
)


class Labelled(HuggingFaceDataset):
    """With a label, as the guide's evaluation wants it."""

    def rows(self):
        for row in super().rows():
            chat = row["messages"]
            if len(chat) == 2 and sum(len(m["content"]) for m in chat) < 600:
                yield {**row, "prompt": chat[:1], "label": chat[1]["content"]}


def data(split):
    return Labelled(
        "HuggingFaceH4/no_robots",
        hf_split=split,
        input_column="messages",
        input_format="messages",
    )


model = Qwen3_0_6B()
dataset, eval_dataset = data("train[:60]"), data("test[:12]")
simple_dataset, complex_dataset = data("train[60:100]"), data("train[100:140]")
recipe = Qwen3_0_6B_Recipe(loss_type="sft_loss", num_epoch=1, save_interval=2)
simple_recipe = complex_recipe = Qwen3_0_6B_Recipe(loss_type="sft_loss", num_rollout=3)

# "Once you have your model, dataset, and training recipe, you're ready to start training"
config = TrainConfig(
    model=model,
    dataset=dataset,
    recipe=recipe,
)

# "While the run is in-progress, you can poll for the latest checkpoint"
with config.launch() as run:
    print(f"Run ID: {run.training_run_id}")
    checkpoint = None
    while True:
        done = run.done()
        latest = run.latest_checkpoint()
        if latest is not None and latest != checkpoint:
            checkpoint = latest
        if done:
            break
        time.sleep(1)
assert not run.error_message and checkpoint is not None, run.error_message

# "Note that you can always access runs by their ID"
assert TrainingRun.from_id(run.training_run_id).latest_checkpoint() == checkpoint

# "Now, we could do offline evals"
deployment = Endpoint.launch(
    model, checkpoint, unauthenticated=True, recreate_if_existing=True
)
deployment.wait_until_ready()
print(f"trained model deployed to {deployment.url}")


def words(text):
    return set(re.findall(r"\w+", text.lower()))


def score(response, label):
    """The guide's is ``response == label``. For free text: does it say anything of the kind?"""
    return 1 if words(response) & words(label) else 0


def run_eval(deployment, max_concurrency: int = 2) -> float:
    from concurrent.futures import ThreadPoolExecutor

    def _score_one(example):
        prompt = example["prompt"][0]["content"]
        msg = deployment.chat(
            [{"role": "user", "content": prompt}],
        )
        response = msg.get("content") or msg.get("reasoning_content") or ""
        return score(response, example["label"])

    with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
        scores = list(executor.map(_score_one, eval_dataset.rows()))
    percent_correct = (
        len([s for s in scores if s == 1]) / len(scores) if scores else float("nan")
    )
    return percent_correct


print("running trained model evaluation...")
correct = run_eval(deployment)
print(f"percent correct: {correct:.1%}")
assert correct > 0
deployment.stop()

# "Or train the model further with the existing checkpoint as a starting point"
simple_config = TrainConfig(
    model=model,
    dataset=simple_dataset,
    recipe=simple_recipe,
)

with simple_config.launch() as simple_run:
    simple_checkpoint = None
    while True:
        done = simple_run.done()
        latest = simple_run.latest_checkpoint()
        if latest is not None and latest != simple_checkpoint:
            simple_checkpoint = latest
        if done:
            break
        time.sleep(1)

complex_config = TrainConfig(
    model=model,
    dataset=complex_dataset,
    resume_from_checkpoint=simple_checkpoint,
    recipe=complex_recipe,
)

with complex_config.launch() as complex_run:
    complex_checkpoint = None
    while True:
        done = complex_run.done()
        latest = complex_run.latest_checkpoint()
        if latest is not None and latest != complex_checkpoint:
            complex_checkpoint = latest
        if done:
            break
        time.sleep(1)
assert complex_run.step == 3 and complex_checkpoint is not None, complex_run.error_message
print("The guide's samples run with only the import changed.")
