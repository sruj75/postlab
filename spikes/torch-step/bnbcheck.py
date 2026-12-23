"""Are 4-bit (NF4) forward and backward passes correct on a Mac GPU?

Compares bitsandbytes' Linear4bit on MPS with a plain float32 layer holding the same
dequantized weights, on the CPU: output, and gradient with respect to the input (all that
LoRA needs from the frozen base layer).

Run: python -I spikes/torch-step/bnbcheck.py
"""

import json
import time

import bitsandbytes as bnb
import torch
import torch.nn.functional as F

torch.manual_seed(0)
out = {"torch": torch.__version__, "bitsandbytes": bnb.__version__}
rel = lambda a, b: ((a - b).norm() / b.norm()).item()  # noqa: E731

for double in (False, True):
    for dtype in (torch.float32, torch.float16, torch.bfloat16):
        w = torch.randn(1536, 896) * 0.02
        layer = bnb.nn.Linear4bit(
            896,
            1536,
            bias=False,
            compute_dtype=dtype,
            quant_type="nf4",
            compress_statistics=double,
        )
        layer.load_state_dict({"weight": w})
        layer = layer.to("mps")
        deq = bnb.functional.dequantize_4bit(layer.weight.data, layer.weight.quant_state)
        deq = deq.float().cpu()
        x = torch.randn(4, 100, 896)
        g = torch.randn(4, 100, 1536)
        x_ref = x.clone().requires_grad_()
        y_ref = F.linear(x_ref, deq)
        y_ref.backward(g)
        x_mps = x.to("mps", dtype).requires_grad_()
        t = time.perf_counter()
        y = layer(x_mps)
        y.backward(g.to("mps", y.dtype))
        torch.mps.synchronize()
        out[f"nf4 double={double} {dtype}"] = {
            "quantization_error": round(rel(deq, w), 4),
            "forward_error": rel(y.detach().float().cpu(), y_ref.detach()),
            "input_grad_error": rel(x_mps.grad.float().cpu(), x_ref.grad),
            "first_call_s": round(time.perf_counter() - t, 3),
        }
print(json.dumps(out, indent=2))
