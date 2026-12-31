"""The real engine with a tiny model in place of each real one, for several PostLabs on one Mac.

    python tiny.py UNPLUGGED [the engine's own arguments]

The tiny one has the real one's name, tokenizer and number of layers, but layers 32 numbers wide,
made up and not downloaded. PostLab still plans with the real one's size, so a model that has room on
no Mac is split here too. Each layer waits as long as a real one would compute, which several engines
can do at the same time, as if each had a Mac of its own.
"""

import functools
import os
import runpy
import sys
import time

import torch

from postlab.engine import app, guards, part_file
from postlab.engine.part import cut

WAITS_S = 2e-5  # for one token in one layer of a 0.6B, forward. Back takes as long again
WIDTH, WIDTH_0_6B = 32, 1024


class Wait(torch.autograd.Function):
    """Changes nothing, and takes its time both ways."""

    @staticmethod
    def forward(ctx, x, seconds):
        ctx.seconds = seconds
        time.sleep(seconds)
        return x.view_as(x)

    @staticmethod
    def backward(ctx, grad):
        time.sleep(ctx.seconds)
        return grad, None


def make(base_model, layers=None):
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

    folder, real = part_file.load_config(base_model)
    config = AutoConfig.from_pretrained(folder)
    for name, value in {
        "hidden_size": WIDTH,
        "intermediate_size": 2 * WIDTH,
        "num_attention_heads": 2,
        "num_key_value_heads": 1,
        "head_dim": WIDTH // 2,
        "initializer_range": WIDTH**-0.5,  # with the usual 0.02 it hardly learns
        "quantization_config": None,
    }.items():
        setattr(config, name, value)
    torch.manual_seed(0)  # so that every Mac has the same one
    model = AutoModelForCausalLM.from_config(config, dtype=torch.float32).eval()
    waits = WAITS_S * (real["hidden_size"] / WIDTH_0_6B) ** 2
    for layer in model.model.layers:
        layer.register_forward_pre_hook(
            lambda _, given: (Wait.apply(given[0], waits * given[0].shape[:2].numel()), *given[1:])
        )
    return model if layers is None else cut(model, layers), AutoTokenizer.from_pretrained(folder)


if __name__ == "__main__":
    unplugged = sys.argv.pop(1)
    guards.Guards = functools.partial(guards.Guards, on_battery=lambda: os.path.exists(unplugged))
    real = app.create_app
    app.create_app = lambda key, **how: real(key, make, **{**how, "download": lambda _: None})
    sys.argv[0] = "postlab.engine"
    runpy.run_module("postlab.engine", run_name="__main__")
