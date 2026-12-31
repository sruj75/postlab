"""The losses, from the log-probabilities of a batch's tokens. All are sums over the tokens, as
Tinker publishes them (https://tinker-docs.thinkingmachines.ai/tinker/losses/).

``stable_reinforce``: Tinker publishes its KL part, but not the rest. That is score centering
(Marek and Ryabinin 2026, https://arxiv.org/abs/2609.20807, equation 14), as OpenRL computes it
without importance ratios: with p/q in it, the center would cancel to 0 and nothing would be
centered. It uses the most likely tokens recorded while the answer was written.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import torch
from torch import Tensor

from postlab._losses import Settings

if TYPE_CHECKING:
    from postlab.engine.session import Batch


def compute(
    loss: str, logprobs: Tensor, top: Tensor | None, batch: Batch, settings: Settings
) -> tuple[Tensor, dict[str, float]]:
    """The loss, and what else to report. ``logprobs`` has the shape of the batch's targets.
    ``top``: today's log-probabilities of the recorded most likely tokens."""
    if loss == "cross_entropy":
        return -(logprobs * batch.weights).sum(), {}
    written, advantages = batch.more["logprobs"], batch.more["advantages"]
    if loss == "dro":
        real = batch.real
        apart = (logprobs - written) ** 2
        return -((logprobs * advantages - 0.5 * settings["beta"] * apart) * real).sum(), {}
    if loss == "stable_reinforce":
        return _stable_reinforce(logprobs, top, batch, settings), {}
    # A token without an advantage counts for nothing, however unlikely it was.
    log_ratio = torch.where(advantages != 0, logprobs - written, 0.0)
    if loss == "importance_sampling":
        return -(log_ratio.exp() * advantages).sum(), {}
    low, high = settings["clip_low_threshold"], settings["clip_high_threshold"]
    metrics = {}
    if loss == "gspo":
        # One ratio for the whole answer. Each token has the gradient of its own log-probability.
        inside = batch.more["sequence_ratio_mask"] != 0
        apart = torch.where(inside, logprobs.detach() - written, 0.0)
        answer = apart.sum(1, keepdim=True) / inside.sum(1, keepdim=True)
        log_ratio = answer + logprobs - logprobs.detach()
        ratio = answer.exp()
        metrics["gspo_sequence_log_ratio:mean"] = answer.mean().item()
        metrics["gspo_clipped_fraction:mean"] = (
            ((ratio < low) | (ratio > high)).float().mean().item()
        )
    ratio = log_ratio.exp()
    clipped = ratio.clamp(low, high)
    if loss == "cispo":
        return -(clipped.detach() * logprobs * advantages).sum(), metrics
    return -torch.minimum(ratio * advantages, clipped * advantages).sum(), metrics


def _stable_reinforce(logprobs: Tensor, top: Tensor, batch: Batch, settings: Settings) -> Tensor:
    center = _score_center(top, batch.more["top_logprobs"])
    loss = -((logprobs - (center - center.detach())) * batch.more["advantages"]).sum()
    # How far the model has moved since it wrote these tokens, one sample per token.
    log_ratio = logprobs - batch.more["logprobs"]
    kl = -log_ratio if settings["kl_estimator"] == "k1" else log_ratio.exp() - 1 - log_ratio
    return loss + settings["kl_coeff"] * torch.where(batch.more["sampled"] != 0, kl, 0.0).sum()


def _score_center(now: Tensor, then: Tensor) -> Tensor:
    """Its gradient is what an answer's token does to the model on average, whichever token it is.
    Taking that away leaves what this token did better or worse than the others. ``then`` has the
    likely tokens' log-probabilities when the answer was written, -inf where nothing was recorded.
    All other tokens count as one, and are taken to be as likely among each other as they are now.
    """
    known = then.isfinite()
    p = torch.where(known, now.detach().exp(), 0.0)
    q = torch.where(known, then.exp(), 0.0)
    p_rest, q_rest = (1 - p.sum(-1)).clamp_min(0), (1 - q.sum(-1)).clamp_min(0)
    grew = torch.where(p_rest > 1e-12, q_rest / p_rest.clamp_min(1e-12), (q_rest > 0).float())
    return ((q - grew[..., None] * p) * torch.where(known, now, 0.0)).sum(-1)
