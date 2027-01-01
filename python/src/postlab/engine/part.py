"""Some of a model's layers in a row, for one that several Macs hold together (SPEC-split-model).

A group of examples goes forward through the Macs, each doing its layers, and its gradients come
back the same way. The numbers are the ones a single Mac would have.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import torch
from torch import Tensor, nn

from postlab import _losses
from postlab import _types as types
from postlab.engine.errors import APIError, finite

if TYPE_CHECKING:
    from postlab.engine.session import Session

Layers = tuple[int, int]  # from the first, up to but not with the second


@dataclass(frozen=True)
class Held:
    """Which layers of the model this Mac has. Put on the model by whoever loads it."""

    layers: Layers
    count: int  # the whole model's
    tied: bool  # the whole model scores words with what it reads them with
    words: int  # it knows

    @property
    def has_last(self) -> bool:
        return self.layers[1] == self.count

    @property
    def is_whole(self) -> bool:
        return self.layers == (0, self.count)


def held_by(model: nn.Module) -> Held:
    if (held := getattr(model, "postlab_held", None)) is not None:
        return held
    head = model.get_output_embeddings()
    tied = head is None or head.weight is model.get_input_embeddings().weight
    count = len(model.get_decoder().layers)
    return Held((0, count), count, tied, model.config.get_text_config().vocab_size)


def cut(model: nn.Module, layers: Layers) -> nn.Module:
    """Only these layers of a model that's here whole."""
    held, decoder = held_by(model), model.get_decoder()
    check(layers, (0, held.count))
    decoder.layers = nn.ModuleList(decoder.layers[slice(*layers)])
    decoder.config.num_hidden_layers = len(decoder.layers)
    model.postlab_held = replace(held, layers=layers)
    return model


def settings_of(loss: str, given: dict[str, Any] | None) -> dict[str, Any]:
    try:
        return _losses.settings_of(loss, given)
    except _losses.BadLoss as e:
        raise APIError(422, "invalid_request", str(e)) from None


def check(layers: Layers, within: Layers) -> None:
    if not within[0] <= layers[0] < layers[1] <= within[1]:
        raise APIError(422, "invalid_request", f"This Mac has no layers {layers[0]}-{layers[1]}.")


@dataclass
class _UnderWay:
    """A group that went forward and comes back."""

    came: Tensor | None  # from the Mac before
    went: Tensor  # to the one after, or the loss
    layers: Layers
    scale: float


@dataclass
class Relay:
    """The groups that pass through a session's layers. On the engine's worker, like the session."""

    session: Session
    under_way: dict[str, _UnderWay] = field(default_factory=dict)
    # Gradients of groups that not every Mac has said yes to yet: (their places, them).
    waiting: dict[str, tuple[list[int], list[Tensor]]] = field(default_factory=dict)

    def forward(
        self,
        group: str,
        layers: Layers,
        data: list[types.Datum],
        came: Tensor | None = None,
        loss_fn: str = "cross_entropy",
        settings: dict[str, Any] | None = None,
        scale: float = 1.0,
        forward_only: bool = False,
    ) -> Tensor | types.ForwardBackwardOutput:
        """What the next Mac goes on with, or how good it was after the last layer. ``came``: what
        the Mac before has made of it."""
        s = self.session
        check(layers, s.held.layers)
        first, last = layers[0] == 0, layers[1] == s.held.count
        if first == (came is not None):
            raise APIError(422, "invalid_request", "Only the first layers start from the text.")
        settings = settings_of(loss_fn, settings)
        batch = s.batch(data, loss_fn)
        if came is not None:
            if came.shape[:2] != batch.inputs.shape:
                raise APIError(422, "invalid_request", "What came isn't of these examples.")
            came = came.to(s.model.device).requires_grad_(not forward_only)
        with torch.set_grad_enabled(not forward_only), s.saving_memory(batch, len(self.under_way)):
            hidden = None  # the whole model scores its words its own way
            if not (first and last):
                with self._only(layers, last) as decoder:
                    start = {"input_ids": batch.inputs} if first else {"inputs_embeds": came}
                    hidden = decoder(**start, use_cache=False)[0]
            if not last:
                if not forward_only:
                    self.under_way[group] = _UnderWay(came, hidden, layers, scale)
                return hidden.detach()
            loss, logprobs, metrics = s.loss(batch, loss_fn, settings, hidden)
        value = finite(loss.item())
        if not forward_only:
            self.under_way[group] = _UnderWay(came, loss * scale, layers, scale)
            s.saw(batch, value)
        return s.output(value, logprobs, metrics, batch)

    def backward(self, group: str, grad: Tensor | None = None) -> tuple[Tensor | None, bool]:
        """What the Mac before goes on with, and whether all numbers could be computed with. If not
        on every Mac, the group is done again by all of them, scaled down."""
        way = self.under_way.pop(group, None)
        if way is None:
            raise APIError(422, "invalid_request", f"No group {group} is under way here.")
        places = self.session.places_of(way.layers)
        params = [self.session.param_list[i] for i in places]
        whose = params if way.came is None else [way.came, *params]
        if grad is not None:
            grad = grad.to(way.went.device, way.went.dtype)
        found = list(torch.autograd.grad(way.went, whose, grad))
        good = bool(torch.isfinite(nn.utils.get_total_norm(found)))
        back = None if way.came is None else found.pop(0)
        self.waiting[group] = places, [g / way.scale for g in found]
        return back, good

    def settle(self, group: str, counts: bool) -> None:
        """Whether it was good on every Mac. Only then it's part of the step."""
        self.under_way.pop(group, None)
        places, grads = self.waiting.pop(group, ([], []))
        if counts:
            self.session.add(places, grads)

    def forget(self) -> None:
        """The step so far, all of it: it's done again from its start."""
        self.under_way.clear()
        self.waiting.clear()
        self.session.forget_gradients()

    @contextlib.contextmanager
    def _only(self, layers: Layers, last: bool) -> Iterator[nn.Module]:
        decoder, start = self.session.model.get_decoder(), self.session.held.layers[0]
        whole, norm = decoder.layers, decoder.norm
        decoder.layers = whole[layers[0] - start : layers[1] - start]
        if not last:
            decoder.norm = nn.Identity()  # it belongs after the last layer
        try:
            yield decoder
        finally:
            decoder.layers, decoder.norm = whole, norm
