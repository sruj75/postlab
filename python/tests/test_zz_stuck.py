import asyncio, faulthandler, os, sys, threading, time
import pytest
from tests.net.test_peers import *  # noqa
from tests.net import test_peers as tp
from tests.gateway.test_helpers import many, slow  # noqa
from tests.gateway import test_helpers as th
from tests.gateway.conftest import gateway, quickly  # noqa
from postlab.net import peers, endpoint

for name in [n for n in dir() if n.startswith("test_")]:
    del globals()[name]
if os.environ.get("OLD"):
    real = asyncio.timeout
    from postlab.net import dial
    class NoTimeout:
        def __getattr__(self, name): return getattr(asyncio, name)
        def timeout(self, s): return real(None)
    async def old(conn, report, _w=dial.watch_paths): await _w(conn, report)
    dial_asyncio = NoTimeout()
    import types as _t
    g = dict(dial.__dict__, asyncio=dial_asyncio)
    peers.watch_paths = _t.FunctionType(dial.watch_paths.__code__, g)
N = int(os.environ.get("N", "40"))
T0 = time.monotonic()
def note(*a): print("STUCK", "%.2f" % (time.monotonic() - T0), *a, flush=True)

def stacks(loop, why):
    done = threading.Event()
    def go():
        for t in asyncio.all_tasks(loop):
            where = []
            for f in t.get_stack(limit=6): where.append(f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}")
            c = t.get_coro()
            while c is not None and hasattr(c, "cr_await"):
                if c.cr_frame: where.append(f"{os.path.basename(c.cr_frame.f_code.co_filename)}:{c.cr_frame.f_lineno} {c.cr_code.co_name}")
                c = c.cr_await
            note(why, "TASK", " < ".join(dict.fromkeys(where)))
        done.set()
    loop.call_soon_threadsafe(go)
    note(why, "loop answers" if done.wait(5) else "LOOP IS BLOCKED")

@pytest.mark.parametrize("n", range(N))
def test_peers_at_once(make_mac, n):
    macs = [make_mac() for _ in range(6)]
    for mac in macs:
        endpoint.run(call(mac.peers.know, {m.id: m.addresses for m in macs if m is not mac}))
    end = time.monotonic() + 25
    while time.monotonic() < end and not all(a.sees(b) for a in macs for b in macs if a is not b): time.sleep(0.02)
    bad = [(i, j) for i, a in enumerate(macs) for j, b in enumerate(macs) if a is not b and not a.sees(b)]
    if bad:
        note("PEERS", n, bad, "order", sorted(range(6), key=lambda i: macs[i].id))
        for i, j in bad:
            for a, b, x, y in ((macs[i], macs[j], i, j), (macs[j], macs[i], j, i)):
                k = a.peers._known[b.id]
                note(" ", x, "->", y, "talk", k.talk and ("dialled" if k.talk.dialled else "came", round(time.monotonic() - k.talk.began, 1), k.talk._missed), "dial", k.dial, "paths", k.talk and [(p.is_selected, p.is_relay, p.rtt_ms) for p in k.talk.conn.paths()], "hello", k.said_hello, "heard", k.heard, "wait", k.wait, [e for e in a.events if e.get("id") == b.id][-6:])
        stacks(endpoint._loop(), "PEERS")
    assert not bad


@pytest.mark.parametrize("n", range(int(os.environ.get("M", "12"))))
def test_answers_from_eight(many, gateway, n):
    alone, said = th.steps(gateway), []
    macs = many(8)
    t = threading.Thread(target=lambda: said.append(th.steps(macs)), daemon=True)
    t.start()
    t.join(75)
    if t.is_alive():
        run = macs.runs.active
        note("ANSWERS", n, "team", [(h.id, h.layers, h.under_way, h.lost) for h in run.team.hands] if run.team else None, "waits", run.waits_for, "ended", run.ended, "order", run.order.locked(), "helpers", {k: (h.why_gone, h.may_train, bool(h.hand)) for k, h in run.helpers.items()}, "busy", macs.busy(), "helping", macs.helping())
        stacks(macs.loop, "GATEWAY")
        for i, e in enumerate(macs.engines):
            loops = [f.f_locals.get("self") for tid, f0 in sys._current_frames().items() if tid == e.thread.ident for f in walk(f0) if f.f_code.co_name == "run_forever"]
            if loops: stacks(loops[0], f"ENGINE {i}")
        faulthandler.dump_traceback(all_threads=False)
    assert said == [alone]


def walk(f):
    while f is not None:
        yield f
        f = f.f_back
