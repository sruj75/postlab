"""A session that trains together with others on other Macs (SPEC-shared-batches, SPEC-split-model).

Each call says what to do, and with whom. Nothing is decided here: which Mac has which layers, which
group goes where, and what happens if one leaves is up to the gateway of the run's owner.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import numpy as np
import torch
from torch import Tensor

from postlab import _types as types
from postlab.engine.errors import APIError
from postlab.engine.mail import Mailbox, Post, add_up, packed, together, unpacked
from postlab.engine.part import Relay
from postlab.engine.session import Session

OnWorker = Callable[..., Awaitable[Any]]  # (function, arguments): in the engine's one thread
ADAM = ("exp_avg", "exp_avg_sq")


class Together:
    def __init__(self, session: Session, on_worker: OnWorker, post: Post):
        self.session, self.on_worker, self.post = session, on_worker, post
        self.relay, self.mailbox = Relay(session), Mailbox()
        self._doing: set[asyncio.Task] = set()

    def start(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Until it's done or called off, whether or not anybody waits for it."""
        task = asyncio.create_task(work)
        self._doing.add(task)
        task.add_done_callback(self._doing.discard)
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        return task

    def call_off(self) -> None:
        """All that's under way, and mail that nobody will need."""
        for task in self._doing:
            task.cancel()
        self.mailbox.forget()

    async def part(self, ask: types.PartRequest) -> types.PartResponse:
        """This Mac's layers for one group: forward, and back."""
        came = None
        if ask.before is not None:
            came = unpacked(await self.mailbox.get_whole(f"{ask.group}-on"))

        def forward(*how: Any) -> Any:
            # In one go: else it would only be sent after the groups that wait to be computed.
            made = self.relay.forward(*how)
            return made if ask.after is None else packed(made)

        def backward(grad: Tensor | None) -> tuple[Any, bool]:
            made, good = self.relay.backward(ask.group, grad)
            return (None if ask.before is None else packed(made)), good

        went = await self.on_worker(
            forward,
            ask.group,
            ask.layers,
            ask.data,
            came,
            ask.loss_fn,
            ask.loss_fn_config,
            ask.scale,
            ask.forward_only,
        )
        output = went if ask.after is None else None
        if ask.after is not None:
            await self.post.send_whole(ask.after, f"{ask.group}-on", went)
        if ask.forward_only:
            return types.PartResponse(good=True, output=output)
        grad = None
        if ask.after is not None:
            grad = unpacked(await self.mailbox.get_whole(f"{ask.group}-back"))
        back, good = await self.on_worker(backward, grad)
        if ask.before is not None:
            await self.post.send_whole(ask.before, f"{ask.group}-back", back)
        if ask.before is None and ask.after is None:  # nobody else has a say
            await self.on_worker(self.relay.settle, ask.group, good)
        return types.PartResponse(good=good, output=output)

    def settle(self, groups: dict[str, bool]) -> None:
        for group, counts in groups.items():
            self.relay.settle(group, counts)

    def start_over(self) -> None:
        """Every group since the last step is done again. After ``call_off``."""
        self.relay.forget()

    # The step

    async def add_up(self, ask: types.AddUpRequest) -> types.AddUpResponse:
        """Every Mac ends with the gradients of the whole batch, for the layers it has. A ring is
        the Macs that have the same ones. Gives the sum of their squares, for each ring."""
        self.post.sent.clear()
        squares = await together(*(self._ring(ask.name, ring) for ring in ask.rings))
        return types.AddUpResponse(squares=squares, bytes_per_s=self.post.rate())

    async def _ring(self, name: str, ring: types.Ring) -> float:
        places, name = self.session.places_of(ring.layers), f"{name}-{ring.layers[0]}"
        mine = await self.on_worker(self._gradients, places)
        await add_up(mine, ring.members, ring.place, name, self.mailbox, self.post)
        return await self.on_worker(self._use_gradients, places, mine)

    def _gradients(self, places: list[int]) -> np.ndarray:
        grads, params = self.session.grads or [None] * len(self.session.params), self._params
        return _flat([_or_zeros(grads[i], params[i]) for i in places])

    def _use_gradients(self, places: list[int], flat: np.ndarray) -> float:
        params = [self._params[i] for i in places]
        if self.session.grads is None:
            self.session.grads = [None] * len(self._params)
        for i, grad in zip(places, _like(flat, params), strict=True):
            self.session.grads[i] = grad
        return float(np.dot(flat.astype(np.float64), flat))

    @property
    def _params(self) -> list[Tensor]:
        return self.session.param_list

    # The same weights everywhere

    def fingerprint(self, layers: tuple[int, int]) -> str:
        places = self.session.places_of(layers)
        return hashlib.sha256(_flat([self._params[i] for i in places])).hexdigest()

    async def copy(self, ask: types.CopyRequest) -> types.Ok:
        """These layers' weights and Adam's memory of them, from one Mac to others."""
        name = f"{ask.name}-about"
        if ask.sender is None:
            about, flat = await self.on_worker(self._state, ask.layers)
            for to in ask.to:
                await self.post.send(to, name, json.dumps(about).encode())
            await together(*(self._give(to, ask.name, flat) for to in ask.to))
            return types.Ok(ok=True)
        about = json.loads(await self.mailbox.get(name))
        flat = np.empty(about["numbers"], np.float32)
        data = memoryview(flat).cast("B")
        for at in range(0, len(data), _PIECE):
            came = await self.mailbox.get(f"{ask.name}-{at}")
            data[at : at + len(came)] = came
        await self.on_worker(self._use_state, ask.layers, about["steps"], flat)
        return types.Ok(ok=True)

    async def _give(self, to: types.Member, name: str, flat: np.ndarray) -> None:
        data = memoryview(flat).cast("B")
        for at in range(0, len(data), _PIECE):
            await self.post.send(to, f"{name}-{at}", bytes(data[at : at + _PIECE]))

    def _state(self, layers: tuple[int, int]) -> tuple[dict[str, Any], np.ndarray]:
        params = [self._params[i] for i in self.session.places_of(layers)]
        optimizer, steps, parts = self.session.optimizer, None, list(params)
        if optimizer is not None and params[0] in optimizer.state:
            steps = float(optimizer.state[params[0]]["step"])
            parts += [optimizer.state[p][key] for key in ADAM for p in params]
        flat = _flat(parts)
        return {"numbers": len(flat), "steps": steps}, flat

    def _use_state(self, layers: tuple[int, int], steps: float | None, flat: np.ndarray) -> None:
        params = [self._params[i] for i in self.session.places_of(layers)]
        count = sum(p.numel() for p in params)
        if len(flat) != count * (1 if steps is None else 1 + len(ADAM)):
            raise APIError(422, "invalid_request", "The Macs have different layers.")
        for p, new in zip(params, _like(flat[:count], params), strict=True):
            p.data.copy_(new)
        optimizer = self.session.optimizer = self.session.optimizer or self.session.new_optimizer()
        for p in params:
            optimizer.state.pop(p, None)
        if steps is None:
            return
        for i, key in enumerate(ADAM, start=1):
            its = _like(flat[i * count : (i + 1) * count], params)
            for p, new in zip(params, its, strict=True):
                optimizer.state[p] |= {"step": torch.tensor(steps), key: new}


_PIECE = 8 * 2**20


def _or_zeros(grad: Tensor | None, like: Tensor) -> Tensor:
    return torch.zeros_like(like) if grad is None else grad


def _flat(tensors: list[Tensor]) -> np.ndarray:
    return np.concatenate([t.detach().float().cpu().numpy().ravel() for t in tensors])


def _like(flat: np.ndarray, tensors: list[Tensor]) -> list[Tensor]:
    """The same numbers in the shape of these, and where they are."""
    found, at = [], 0
    for t in tensors:
        part = torch.from_numpy(flat[at : at + t.numel()].copy()).view(t.shape)
        found.append(part.to(t.device, t.dtype))
        at += t.numel()
    return found
