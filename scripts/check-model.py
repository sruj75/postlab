"""The three checks of SPEC-models, on this Mac, with a model's real files:

    cd python && .venv/bin/python ../scripts/check-model.py Qwen/Qwen3-0.6B [--lr 1e-4]

1. 50 steps lower the loss on examples that aren't trained on.
2. One example of 2,048 tokens trains within the memory the model is said to need.
3. The adapter gives the same words in stock transformers and peft, at temperature 0.

Prints a line for docs/models.md. Exits 1 if a check fails. Downloads the model if it isn't there:
set HF_HOME to keep it somewhere else.
"""

import argparse
import sys
import tempfile
import threading
import time
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoConfig, AutoModelForCausalLM

from postlab import _types as types
from postlab import models
from postlab._client import load_tokenizer
from postlab.chats import load_examples, to_datum
from postlab.engine import device, sampling
from postlab.engine.checkpoints import Store
from postlab.engine.session import Session, load_model

GB = 2**30
STEPS, BATCH, HELD_OUT = 50, 4, 16
SAMPLE = Path(__file__).parents[1] / "spec/fixtures/pirate_toy.jsonl"
QUESTION = [{"role": "user", "content": "What is the capital of Italy?"}]


class Peak:
    """The most memory that tensors held at once, looked at every few milliseconds."""

    def __enter__(self):
        self.most, self._over = 0, threading.Event()
        self._thread = threading.Thread(target=self._watch)
        self._thread.start()
        return self

    def _watch(self):
        while not self._over.wait(0.003):
            self.most = max(self.most, device.memory_bytes())

    def __exit__(self, *_):
        self._over.set()
        self._thread.join()


def mean_loss(session: Session, data: list[types.Datum]) -> float:
    total = sum(session.forward([d]).metrics["loss:sum"] for d in data)
    return total / sum(sum(d.loss_fn_inputs["weights"].data) for d in data)


def our_words(session: Session, tok, prompt: list[int]) -> list[int]:
    greedy = types.SamplingParams(max_tokens=40, temperature=0.0)
    ask = types.Ask(prompt=prompt, sampling_params=greedy)
    (answer,) = sampling.answer(session.model, tok, [ask])
    return list(answer.sequences[0].tokens)


def stock_words(file: str, adapter: Path, prompt: list[int]) -> tuple[list[int], list[int]]:
    """With the adapter, and without it, by libraries that know nothing of PostLab."""
    config = AutoConfig.from_pretrained(file)
    # As the engine does on a Mac. In the file's own bfloat16 a near tie can fall the other way.
    config.quantization_config["bnb_4bit_compute_dtype"] = "float16"
    how = {"config": config, "dtype": torch.float16, "device_map": {"": "mps"}}
    model = AutoModelForCausalLM.from_pretrained(file, **how)
    ids = torch.tensor([prompt], device="mps")
    kw = {
        "attention_mask": torch.ones_like(ids),
        "max_new_tokens": 40,
        "do_sample": False,
        "repetition_penalty": 1.0,
    }
    plain = model.generate(ids, **kw)[0, len(prompt) :].tolist()
    tuned = PeftModel.from_pretrained(model, adapter).generate(ids, **kw)[0, len(prompt) :].tolist()
    return tuned, plain


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("model", help="Tinker's name")
    ap.add_argument("--lr", type=float, default=1e-4)
    args = ap.parse_args()
    model = next(m for m in models.MODELS if m.name == args.model)
    tok = load_tokenizer(model.file)
    data = [to_datum(tok, example, 512)[0] for example in load_examples(SAMPLE)]
    held_out, train = data[:HELD_OUT], data[HELD_OUT:]

    request = types.CreateSessionRequest(base_model=model.file, rank=32, lora_alpha=32, seed=1)
    session = Session.create("s_c4ec4e", request, load_model)
    session.room = model.need_gb * GB  # as on the smallest Mac that takes it
    before, began, tokens = mean_loss(session, held_out), time.monotonic(), 0
    for step in range(STEPS):
        batch = [train[(step * BATCH + i) % len(train)] for i in range(BATCH)]
        session.forward_backward(batch)
        session.optim_step(types.AdamParams(learning_rate=args.lr))
        tokens += sum(d.model_input.length for d in batch)
    speed = tokens / (time.monotonic() - began)
    after = mean_loss(session, held_out)
    print(f"1. held-out loss {before:.2f} -> {after:.2f}, {speed:.0f} tokens/s", flush=True)

    ids = [(i * 7919) % 50_000 + 100 for i in range(2049)]
    inputs = {"target_tokens": ids[1:], "weights": [1.0] * 2048}
    long = types.Datum(model_input=types.ModelInput.from_ints(ids[:-1]), loss_fn_inputs=inputs)
    device.free_unused()
    with Peak() as peak:
        session.forward_backward([long])
    used = peak.most / GB
    print(f"2. 2,048 tokens: {used:.2f} GB, said to need {model.need_gb}", flush=True)
    session.grads = None

    prompt = tok.apply_chat_template(
        QUESTION, add_generation_prompt=True, tokenize=True, return_dict=False
    )
    ours = our_words(session, tok, prompt)
    with tempfile.TemporaryDirectory() as folder:
        store = Store(Path(folder))
        store.open_session("s_c4ec4e")
        store.save(session, "sampler_weights", "a")
        del session
        device.free_unused()
        stock, plain = stock_words(model.file, Path(folder) / "s_c4ec4e/sampler_weights/a", prompt)
    print(f"3. {'the same' if stock == ours else 'DIFFERENT'} in stock peft: {tok.decode(ours)!r}")
    if stock != ours:
        print(f"   it says: {tok.decode(stock)!r}\n   {ours}\n   {stock}")
    ok = [after < before, used <= model.need_gb, stock == ours and stock != plain]
    marks = " | ".join(
        [
            f"{before:.2f} → {after:.2f}",
            f"{used:.2f} of {model.need_gb} GB",
            "same words" if ok[2] else "different",
        ]
    )
    print(
        f"| `{model.name}` | {marks} | {speed:.0f} tokens/s | {'Passed' if all(ok) else 'FAILED'} |"
    )
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
