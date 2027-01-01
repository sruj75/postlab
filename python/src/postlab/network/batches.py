"""A batch, cut into groups that fit in a Mac's memory, and put together again."""

from __future__ import annotations

from postlab import _types as types


def groups(lengths: list[int], tokens_at_once: int) -> list[list[int]]:
    """Which examples go together. A group takes the room of its longest one times its size."""
    if len(lengths) * max(lengths) <= tokens_at_once:
        return [list(range(len(lengths)))]
    found: list[list[int]] = []
    for i in sorted(range(len(lengths)), key=lengths.__getitem__):
        if found and (len(found[-1]) + 1) * lengths[i] <= tokens_at_once:
            found[-1].append(i)
        else:
            found.append([i])
    return found


class Batch:
    """What the script asked for, and what's known of the answer so far."""

    def __init__(self, ask: types.ForwardBackwardRequest):
        self.ask = ask
        self.lengths = [d.model_input.length for d in ask.data]
        self._outputs: list[dict[str, types.TensorData]] = [{}] * len(ask.data)
        self._metrics: dict[str, float] = {}

    def part(self, group: list[int]) -> types.ForwardBackwardRequest:
        return self.ask.model_copy(update={"data": [self.ask.data[i] for i in group]})

    def size(self, group: list[int]) -> int:
        return len(group) * max(self.lengths[i] for i in group)

    def got(self, group: list[int], out: types.ForwardBackwardOutput) -> None:
        for i, one in zip(group, out.loss_fn_outputs, strict=True):
            self._outputs[i] = one
        for name, value in out.metrics.items():
            # Sums, or means over the examples: the ending says which.
            share = len(group) / len(self.lengths) if name.endswith(":mean") else 1
            self._metrics[name] = self._metrics.get(name, 0.0) + value * share

    def whole(self) -> types.ForwardBackwardOutput:
        return types.ForwardBackwardOutput(
            loss_fn_output_type="ArrayRecord",
            loss_fn_outputs=self._outputs,
            metrics=self._metrics,
        )
