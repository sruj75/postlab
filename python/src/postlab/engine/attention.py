"""Training on long examples. Usual attention compares every token with every other one, and keeps
all of that for the way back: at 8,000 tokens it's more than the rest of the model. Here some tokens
at a time are compared, and again on the way back. The numbers are the same."""

from __future__ import annotations

import torch
import torch.nn.functional as F
from torch import Tensor, nn
from torch.autograd.function import once_differentiable
from transformers import AttentionInterface
from transformers.integrations.sdpa_attention import sdpa_attention_forward
from transformers.masking_utils import ALL_MASK_ATTENTION_FUNCTIONS, AttentionMaskInterface

NAME = "postlab_in_pieces"
AT_ONCE = 512  # tokens that are compared with all before them
LONG = 1024  # from here on it's worth it


def _piece(
    start: int, query: Tensor, key: Tensor, value: Tensor, mask: Tensor | None, scale: float | None
) -> Tensor:
    end = min(start + AT_ONCE, query.shape[2])
    if mask is None:
        places = torch.arange(end, device=query.device)
        seen = places <= places[start:, None]
    else:
        seen = mask[..., start:end, :end]
    query, key, value = query[:, :, start:end], key[:, :, :end], value[:, :, :end]
    return F.scaled_dot_product_attention(query, key, value, seen, scale=scale)


class _InPieces(torch.autograd.Function):
    """Not ``checkpoint``: it holds on to what goes in, also when the whole layer is done again."""

    @staticmethod
    def forward(ctx, query, key, value, mask, scale):
        ctx.save_for_backward(query, key, value, mask)
        ctx.scale = scale
        starts = range(0, query.shape[2], AT_ONCE)
        return torch.cat([_piece(at, query, key, value, mask, scale) for at in starts], 2)

    @staticmethod
    @once_differentiable
    def backward(ctx, grad):
        *inputs, mask = ctx.saved_tensors
        inputs = [x.detach().requires_grad_() for x in inputs]
        sums = [torch.zeros_like(x) for x in inputs]
        for at in range(0, grad.shape[2], AT_ONCE):
            with torch.enable_grad():
                found = _piece(at, *inputs, mask, ctx.scale)
            parts = torch.autograd.grad(found, inputs, grad[:, :, at : at + AT_ONCE])
            for whole, part in zip(sums, parts, strict=True):
                whole += part
        return *sums, None, None


def _attention(
    module: nn.Module,
    query: Tensor,
    key: Tensor,
    value: Tensor,
    attention_mask: Tensor | None,
    dropout: float = 0.0,
    scaling: float | None = None,
    **more,
) -> tuple[Tensor, None]:
    heads, count = query.shape[1], query.shape[2]
    if count <= LONG or key.shape[2] != count:
        return sdpa_attention_forward(
            module, query, key, value, attention_mask, dropout, scaling, **more
        )
    key, value = (x.repeat_interleave(heads // x.shape[1], 1) for x in (key, value))
    found = _InPieces.apply(query, key, value, attention_mask, scaling)
    return found.transpose(1, 2).contiguous(), None


AttentionInterface.register(NAME, _attention)
AttentionMaskInterface.register(NAME, ALL_MASK_ATTENTION_FUNCTIONS["sdpa"])


def use(model: nn.Module) -> None:
    """Whatever the length: a layer that's done again on the way back must do the same."""
    config = model.config.get_text_config()
    if config._attn_implementation == "sdpa":
        config._attn_implementation = NAME
