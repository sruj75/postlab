import sys; sys.path.insert(0, __import__("os").path.dirname(__file__))
import mlx.core as mx, mlx.nn as nn
from mlx.utils import tree_flatten, tree_map
from mlx_lm import load
from mlx_lm.tuner.utils import linear_to_lora_layers
import spike as S

def err(parts, whole):
    acc = tree_map(lambda *xs: sum(xs[1:], xs[0]), *parts)
    num = sum(((a-b).astype(mx.float32)**2).sum().item() for (_,a),(_,b) in zip(tree_flatten(acc), tree_flatten(whole)))
    den = sum((b.astype(mx.float32)**2).sum().item() for _,b in tree_flatten(whole))
    return (num/den)**0.5

for dtype in ["float16", "float32"]:
    model, tok = load("mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    if dtype == "float32": model.set_dtype(mx.float32)
    model.freeze(); linear_to_lora_layers(model, -1, {"rank":32,"scale":20.0,"dropout":0.0})
    lora_dtype = next(v.dtype for k,v in tree_flatten(model.trainable_parameters()))
    data = [S.to_datum(tok,p,a) for p,a in S.EXAMPLES]
    lg = nn.value_and_grad(model, S.loss_sum)
    gb = lg(model, *S.pad_batch(data))[1]; gb2 = lg(model, *S.pad_batch(data))[1]
    g1 = lg(model, *S.pad_batch(data[:2]))[1]; g2 = lg(model, *S.pad_batch(data[2:]))[1]
    singles = [lg(model, *S.pad_batch([d]))[1] for d in data]
    print(dtype, "lora", lora_dtype, "| repeat:", f"{err([gb2], gb):.2e}", "| 2+2:", f"{err([g1,g2], gb):.2e}", "| 1x4:", f"{err(singles, gb):.2e}")
