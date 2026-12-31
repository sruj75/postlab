"""Engines that train one run together, over HTTP. The gateway's part is played by hand here."""

import asyncio
import functools
import uuid
from collections import defaultdict

import httpx
import pytest

from postlab import _types as types
from postlab.engine.app import create_app

from ..conftest import KEY, EngineServer
from .conftest import tiny_factory

CREATE = types.CreateSessionRequest(base_model="unsloth/tiny-bnb-4bit", rank=4, seed=1)
COUNT = 6
HEADERS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


class Mac:
    def __init__(self, folder, layers):
        app = create_app(KEY, tiny_factory(count=COUNT), sessions_dir=folder)
        self.server = EngineServer(app=app)
        self.state, self.layers = app.state.engine, layers
        self.http = httpx.AsyncClient(base_url=self.server.url, headers=HEADERS, timeout=10)

    async def begin(self, name):
        layers = None if self.layers == (0, COUNT) else self.layers
        req = CREATE.model_copy(update={"layers": layers})
        r = await self.http.post("/v1/sessions", content=req.model_dump_json())
        assert r.status_code == 200, r.text
        self.me = types.Member(
            mac=name, session_id=r.json()["session_id"], url=self.server.url, key=KEY
        )

    async def __call__(self, what, body=None, key=None):
        path = f"/v1/sessions/{self.me.session_id}/{what}"
        headers = {"Idempotency-Key": key or uuid.uuid4().hex}
        r = await self.http.post(path, content=body and body.model_dump_json(), headers=headers)
        if r.status_code != 200:
            raise RuntimeError(r.text)
        return r.json()

    @property
    def weights(self):
        return {k: v.clone() for k, v in self.state.session.adapter_weights().items()}


@pytest.fixture
def macs(tmp_path):
    made = []

    def make(*layers):
        made.extend(Mac(tmp_path / str(i), held) for i, held in enumerate(layers))
        return made

    yield make
    for mac in made:
        mac.server.stop()


def in_a_loop(test):
    @functools.wraps(test)
    def run(*args, **kwargs):
        asyncio.run(asyncio.wait_for(test(*args, **kwargs), 60))

    return run


async def group(name, data, *way, **more):
    """Through these (Mac, layers)."""
    asks = []
    for i, (mac, layers) in enumerate(way):
        around = {
            "before": way[i - 1][0].me if i else None,
            "after": way[i + 1][0].me if i + 1 < len(way) else None,
        }
        ask = types.PartRequest(group=name, layers=layers, data=data, **around, **more)
        asks.append(mac("part", ask))
    said = await asyncio.gather(*asks)
    good = all(s["good"] for s in said)
    settled = types.SettleRequest(groups={name: good})
    await asyncio.gather(*(mac("settle", settled) for mac, _ in way))
    return said[-1]["output"]["metrics"]["loss:sum"]


def rings(macs):
    """Layers that the same Macs have, together."""
    holders = [tuple(m for m in macs if m.layers[0] <= i < m.layers[1]) for i in range(COUNT)]
    found = []
    for i, who in enumerate(holders):
        if found and found[-1][1] == who:
            found[-1] = ((found[-1][0][0], i + 1), who)
        else:
            found.append(((i, i + 1), who))
    return found


async def step(macs, name, params):
    mine, squares = defaultdict(list), 0.0
    for layers, who in rings(macs):
        for place, mac in enumerate(who):
            ring = types.Ring(layers=layers, members=[m.me for m in who], place=place)
            mine[mac].append((ring, place == 0))
    said = await asyncio.gather(
        *(m("add_up", types.AddUpRequest(name=name, rings=[r for r, _ in mine[m]])) for m in macs)
    )
    for mac, one in zip(macs, said, strict=True):
        squares += sum(s for s, (_, first) in zip(one["squares"], mine[mac], strict=True) if first)
    prints = defaultdict(set)
    for mac in macs:
        of = [ring.layers for ring, _ in mine[mac]]
        ask = types.OptimStepRequest(adam_params=params, grad_norm=squares**0.5, fingerprints_of=of)
        said = await mac("optim_step", ask)
        for layers, one in zip(of, said["fingerprints"], strict=True):
            prints[layers].add(one)
    return prints


TEAMS = {
    "two halves": [(0, 3), (3, 6)],
    "three with all": [(0, 6)] * 3,
    "overlapping": [(0, 4), (2, 6), (0, 6)],
    "five": [(0, 2), (0, 2), (2, 5), (2, 6), (5, 6)],
}


@pytest.mark.parametrize("team", TEAMS.values(), ids=TEAMS.keys())
@in_a_loop
async def test_a_team_ends_with_the_weights_of_one_mac(macs, team, batch4):
    *team, alone = macs(*team, (0, COUNT))
    for i, mac in enumerate([*team, alone]):
        await mac.begin(str(i))

    def way(turn):
        """Whoever has the next layer, another one each time."""
        at, found = 0, []
        while at < COUNT:
            who = [m for m in team if m.layers[0] <= at < m.layers[1]]
            mac = who[turn % len(who)]
            found.append((mac, (at, mac.layers[1])))
            at = mac.layers[1]
        return found

    params = types.AdamParams(learning_rate=1e-2, grad_clip_norm=0.5)
    for n in range(4):
        asks = [group(f"{n}-{i}", [one], *way(i + n)) for i, one in enumerate(batch4)]
        losses = await asyncio.gather(*asks)
        whole = types.ForwardBackwardRequest(data=batch4, loss_fn="cross_entropy")
        right = await alone("forward_backward", whole)
        assert sum(losses) == pytest.approx(right["metrics"]["loss:sum"], rel=1e-5)
        prints = await step(team, f"sum-{n}", params)
        assert all(len(p) == 1 for p in prints.values())
        await alone("optim_step", types.OptimStepRequest(adam_params=params))
    for mac in team:
        for name, weights in mac.weights.items():
            assert (weights - alone.weights[name]).abs().max() < 1e-5


@in_a_loop
async def test_a_mac_that_joins_gets_the_weights_and_adams_memory(macs, batch4):
    old, new, half = macs((0, 6), (0, 6), (3, 6))
    for i, mac in enumerate([old, new, half]):
        await mac.begin(str(i))
    for n in range(2):
        await group(f"a{n}", batch4, (old, (0, 6)))
        await step([old], f"s{n}", types.AdamParams(learning_rate=1e-2))
    for i, (to, layers) in enumerate([(new, (0, 6)), (half, (3, 6))]):
        ask = types.CopyRequest(name=f"join{i}", layers=layers)
        await asyncio.gather(
            old("copy", ask.model_copy(update={"to": [to.me]})),
            to("copy", ask.model_copy(update={"sender": old.me})),
        )
    team = [old, new, half]
    await group("b", batch4, (new, (0, 3)), (half, (3, 6)))
    prints = await step(team, "together", types.AdamParams(learning_rate=1e-2))
    assert all(len(p) == 1 for p in prints.values())
    assert old.state.session.optimizer.state[old.state.session.param_list[0]]["step"] == 3


@in_a_loop
async def test_a_step_that_is_started_over_counts_once(macs, batch4):
    a, b = macs((0, 3), (3, 6))
    await a.begin("a"), await b.begin("b")
    await group("1", batch4[:2], (a, (0, 3)), (b, (3, 6)))
    # Half of a group: the other Mac never gets its part. Its wait is called off.
    ask = types.PartRequest(group="2", layers=(0, 3), data=batch4[2:], after=b.me)
    waits = asyncio.create_task(a("part", ask))
    await asyncio.sleep(0.3)
    await a("start_over"), await b("start_over")
    with pytest.raises(RuntimeError, match="called_off"):
        await waits
    assert a.state.session.grads is None and not a.state.together.relay.under_way
    await group("1", batch4, (a, (0, 3)), (b, (3, 6)))  # the same name again
    assert a.state.session.grads is not None


@in_a_loop
async def test_asked_twice_it_is_done_once(macs, batch4):
    (a,) = macs((0, 6))
    await a.begin("a")
    ask = types.PartRequest(group="1", layers=(0, 6), data=batch4)
    one, two = await asyncio.gather(a("part", ask, key="k"), a("part", ask, key="k"))
    assert one == two
    assert a.state.session.tokens_seen == sum(d.model_input.length for d in batch4)


@in_a_loop
async def test_called_off_because_the_run_is_gone_from_here_says_that(macs, batch4):
    """Then it moves. "Called off" would end it."""
    a, b = macs((0, 3), (3, 6))
    await a.begin("a"), await b.begin("b")
    ask = types.PartRequest(group="1", layers=(3, 6), data=batch4, before=a.me)
    waits = asyncio.create_task(b("part", ask))
    await asyncio.sleep(0.2)
    await b.http.delete(f"/v1/sessions/{b.me.session_id}")
    with pytest.raises(RuntimeError, match="session_not_found"):
        await waits


@in_a_loop
async def test_a_run_that_is_stopped_leaves_nobody_waiting(macs, batch4):
    a, b = macs((0, 3), (3, 6))
    await a.begin("a"), await b.begin("b")
    ask = types.PartRequest(group="1", layers=(3, 6), data=batch4, before=a.me)
    waits = asyncio.create_task(b("part", ask))
    await asyncio.sleep(0.2)
    await b.http.delete(f"/v1/sessions/{b.me.session_id}?reason=stopped_by_host")
    with pytest.raises(RuntimeError, match="called_off|stopped_by_host"):
        await waits
