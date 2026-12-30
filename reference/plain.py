"""The same training as a_run.py's, without PostLab: transformers, PEFT and torch as they come.

    python reference/plain.py OUT FILE    # after a_run.py wrote OUT

FILE is the model on Hugging Face: PostLab's own for a like-for-like comparison (4-bit, in
docs/models.md), or the original. The adapter begins with the same weights.
"""

import json
import sys
import time
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM

out, file = Path(sys.argv[1]), sys.argv[2]
about = json.loads((out / "data.json").read_text())
device = "mps" if torch.backends.mps.is_available() else "cuda"
model = AutoModelForCausalLM.from_pretrained(file, dtype=torch.float16, device_map=device)
model = PeftModel.from_pretrained(model, out / "start", is_trainable=True)
model.gradient_checkpointing_enable()  # less memory, the same numbers
model.enable_input_require_grads()
model.train()
s = about["settings"]
adam = torch.optim.AdamW(
    [p for p in model.parameters() if p.requires_grad],
    lr=s["learning_rate"],
    betas=(s["beta1"], s["beta2"]),
    eps=s["eps"],
    weight_decay=0.0,
)
with (out / f"plain-{file.split('/')[-1]}.jsonl").open("w") as f:
    for number, batch in enumerate(about["batches"], 1):
        began, whole = time.monotonic(), 0.0
        for tokens, asked in batch:  # one by one: nothing to pad
            ids = torch.tensor([tokens], device=device)
            logits = model(input_ids=ids[:, :-1]).logits[0, asked - 1 :].float()
            loss = torch.nn.functional.cross_entropy(logits, ids[0, asked:], reduction="sum")
            loss.backward()
            whole += loss.item()
            del logits, loss
            if device == "mps":
                torch.mps.empty_cache()  # else a Mac with 8 GB swaps after a few steps
        adam.step()
        adam.zero_grad()
        line = {"step": number, "loss": whole / sum(len(t) - n for t, n in batch)}
        print(json.dumps({**line, "seconds": round(time.monotonic() - began, 3)}), file=f)
        f.flush()
