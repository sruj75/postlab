"""A Mac that keeps itself for a run that needs several at once."""

from postlab._types import HOLD_S, TICKET

from .test_owners import CREATE, Mac, code, mac, offer, start  # noqa: F401


def hold(client, ticket="a"):
    return client.put("/v1/hold", headers={TICKET: ticket})


def test_for_a_moment_nobody_else_gets_it(mac, monkeypatch):  # noqa: F811
    now = [100.0]
    mac.app.state.engine.hold._clock = lambda: now[0]
    assert hold(mac.rahul).status_code == 200
    for ask in (
        lambda: hold(mac.priya),
        lambda: hold(mac.rahul, "b"),  # another run of theirs is another run
        lambda: mac.priya.post("/v1/measure"),
        lambda: mac.priya.post("/v1/sessions", json=CREATE),
        lambda: mac.priya.post("/v1/sessions", json={**CREATE, "helping": True}),
        lambda: mac.here.post("/v1/sessions", json=CREATE),
    ):
        assert code(ask()) == (409, "busy")
    assert mac.priya.get("/v1/info").json()["busy"] is True
    # It can't be let go by anybody else.
    mac.priya.delete("/v1/hold", headers={TICKET: "a"})
    now[0] += HOLD_S - 1
    assert code(hold(mac.priya)) == (409, "busy")
    assert hold(mac.rahul).status_code == 200  # asked again: the moment begins again
    now[0] += HOLD_S - 1
    assert code(hold(mac.priya)) == (409, "busy")
    now[0] += 1  # and then their PostLab has crashed
    assert mac.priya.get("/v1/info").json()["busy"] is False
    assert hold(mac.priya).status_code == 200


def test_the_run_it_was_kept_for_gets_it(mac):  # noqa: F811
    hold(mac.rahul)
    made = mac.rahul.post("/v1/sessions", json=CREATE, headers={TICKET: "a"})
    assert made.status_code == 200 and not mac.app.state.engine.hold.on
    assert code(hold(mac.priya)) == (409, "busy")  # now because of the run
    mac.rahul.delete(f"/v1/sessions/{made.json()['session_id']}")
    mac.app.state.engine.turns._free_since = -100
    assert hold(mac.priya).status_code == 200
    mac.priya.delete("/v1/hold", headers={TICKET: "a"})
    assert start(mac.rahul)


def test_only_a_mac_that_could_take_the_run_says_yes(mac):  # noqa: F811
    assert code(mac.rahul.put("/v1/hold")) == (422, "invalid_request")
    offer(mac, available=False)
    assert code(hold(mac.rahul)) == (503, "not_available")
    offer(mac)
    helper = mac.priya.post("/v1/sessions", json={**CREATE, "helping": True})
    assert helper.status_code == 200
    assert hold(mac.rahul).status_code == 200  # a helper makes way
