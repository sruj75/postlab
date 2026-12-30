"""Mail between Macs, and adding up in a ring."""

import asyncio
import functools

import numpy as np
import pytest
import torch

from postlab import _types as types
from postlab.engine import mail
from postlab.engine.errors import APIError
from postlab.engine.mail import CalledOff, Mailbox, add_up, packed, unpacked


def in_a_loop(test):
    @functools.wraps(test)
    def run(*args, **kwargs):
        asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))

    return run


@pytest.mark.parametrize("kind", [torch.float16, torch.bfloat16, torch.float32])
def test_numbers_arrive_as_they_were(kind):
    numbers = torch.randn(3, 5, 7).to(kind)
    there = unpacked(packed(numbers))
    assert there.dtype == kind and torch.equal(there, numbers)


@pytest.mark.parametrize(
    "bad",
    [b"", b"x\ny", b'{"kind":"int8","shape":[1]}\n0', b'{"kind":"float32","shape":[9]}\n0000'],
)
def test_mail_that_cannot_be_read(bad):
    with pytest.raises(APIError, match="can't be read"):
        unpacked(bad)


@in_a_loop
async def test_mail_waits_or_is_waited_for():
    box = Mailbox()
    box.put("a", b"1")
    box.put("a", b"2")  # twice: the answer to the first got lost
    assert await box.get("a") == b"1"
    box.put("a", b"3")
    waits = asyncio.create_task(box.get("b"))
    await asyncio.sleep(0)
    box.put("b", b"4")
    assert await waits == b"4" and not box._here


@in_a_loop
async def test_called_off_reaches_whoever_waits():
    box = Mailbox()
    waits = asyncio.create_task(box.get("a"))
    await asyncio.sleep(0)
    box.forget()
    with pytest.raises(CalledOff):
        await waits


@in_a_loop
async def test_nobody_fills_the_memory(monkeypatch):
    monkeypatch.setattr(mail, "MOST_BYTES", 10)
    box = Mailbox()
    box.put("a", b"12345678")
    with pytest.raises(APIError, match="Too much"):
        box.put("b", b"12345678")


class ByHand:
    """Post without a network, slower for some."""

    def __init__(self, boxes, slow=()):
        self.boxes, self.slow, self.bytes = boxes, slow, 0

    async def send(self, to, name, data):
        await asyncio.sleep(0.002 if to.name in self.slow else 0)
        self.bytes += len(data)
        self.boxes[to.name].put(name, data)


@pytest.mark.parametrize("macs", [1, 2, 3, 5, 8])
@pytest.mark.parametrize("numbers", [3, 1000])
@in_a_loop
async def test_all_end_with_the_same_sum(macs, numbers, monkeypatch):
    monkeypatch.setattr(mail, "PIECE", 256)
    rng = np.random.default_rng(0)
    each = [rng.standard_normal(numbers).astype(np.float32) for _ in range(macs)]
    right = np.sum(np.array(each, np.float64), 0)
    ring = [types.Member(name=str(i), session_id="s") for i in range(macs)]
    boxes = {m.name: Mailbox() for m in ring}
    post = ByHand(boxes, slow={"1"})
    await asyncio.gather(
        *(add_up(each[i], ring, i, "sum", boxes[str(i)], post) for i in range(macs))
    )
    assert all((one == each[0]).all() for one in each)
    np.testing.assert_allclose(each[0], right, atol=1e-5)
    assert post.bytes <= 2 * (macs - 1) * 4 * numbers  # and so each Mac sends at most twice its own
