# Spec: tunnel, from Mac to Mac over iroh

Status: **approved** 2026-12-22, built for 0.3. Module id: `tunnel` ([map](capability-map.md)). How people connect, who may in, how Macs know who's online and the messages between them are in
[SPEC-connections](SPEC-connections.md). This file is about the tunnel, losing the network, downloads that resume, and what it costs. The tunnel carries calls
from Mac to Mac and knows nothing about training: [Network](SPEC-network.md) makes the calls, the [engine](SPEC-engine.md) answers them.

## Objective

One Mac reaches another from any network. Nobody installs anything else, picks a network or sees an IP address, and nothing travels unencrypted.

## New behavior

```
renter's Mac                                                       host's Mac
gateway / app ─HTTP─▶ 127.0.0.1:p  link ══iroh, encrypted══▶ engine's iroh endpoint ──▶ 127.0.0.1:8790
                       (postlab.link)   direct, or via a relay    (same process)          (same HTTP API)
```

**The tunnel.** One QUIC stream carries one HTTP connection, byte for byte. Protocol name (ALPN):
`postlab/http/1`. The idempotency
keys don't change, and the HTTP API gains only resumable downloads (below).

**Host side (`postlab.engine`)**
- Listens on `127.0.0.1` only.
- `--identity-file <path>` turns iroh on. Without it (tests) there is no outside access.
- The identity is a 32-byte secret key, made once and kept in the Keychain (account
  `host-identity`), passed as a `0600` key file. Its public half is the host's
  **endpoint ID**.
- `engine_ready` keeps its fields and still comes as soon as loopback accepts. A new event
  `network` (`endpoint_id`, `online`, `relay`) follows, and again on each change.
  Until the first one, the app says "Starting…": nobody could find this Mac yet.
- With `--connections`, which the app always gives (0.6), only Macs of people you're connected with get in. Any other is turned away before its first request.
- Limits: 320 connections (every Mac that may use this one keeps one open), 32 streams each. When one more
  arrives, the connection idle longest gives way; if all are busy, it's refused. A stream that hasn't sent a
  whole request header in 10 s is closed, and nothing reaches the engine before that.

**Losing the network** (0.4.1): every 2 seconds the host looks whether this Mac has a route to the
internet (it sends nothing for that). Without one it says so, whatever iroh says about its relay, and on
any change it tells iroh, which then reconnects at once.

**Renter side (`postlab.link`)**, one long-lived helper that runs as long as PostLab does (0.6). For runs:
- Reads JSON lines on stdin, like `postlab.app.tryit`: `{"cmd":"open","id":"<endpoint id>","port":0}` and
  `{"cmd":"close","id":…}`. Answers on stdout: `{"event":"link_open","id":…,"port":p}`. All its commands and events are in `link.py`.
- These ports are on `127.0.0.1` only.
- If a connection dies it closes that host's local sockets at once, so the 60 s of retries
  start, and dials again for the next one.
- Loopback ports change between launches, so a job's `job.json` records the host's endpoint ID, and
  Try it and Finish find the host by that instead of by address.
- If the helper itself dies, the app restarts it and asks for the same port back.
- It has a lasting identity of its own (Keychain account `link-identity`), and hosts recognise this Mac by it.

**Direct or through a relay** (0.6): `peer` events say which, and Network shows it.

**Adapter downloads resume.** `GET /weights/archive` accepts `Range`, and the download continues from the
last byte it has. The 60 s of retries start again whenever bytes arrive. Before, the budget counted
from the start of the request, so any drop after the first minute of a download failed the job. A new progress
event, `download {done_bytes, total_bytes}`, lets the app show it.

**App:** Share this Mac says in one line whether others can reach it: "Reachable from anywhere", "Connecting…", or that there's no internet.

## Privacy: what others can see

- **iroh's lookup server** (`dns.iroh.link`): the host's endpoint ID and its relay's address.
- **A relay:** both IP addresses, times and amount of data. Never contents: encryption is end to end.
- PostLab sends neither the Mac's name, nor its specs, nor a key to either of them.

## Costs we accept

- **It needs internet on both Macs**, even side by side on one Wi-Fi. The data still goes
  directly between them.
- **Public relays** are for development and testing by iroh's own description: speed-limited, with
  no uptime promise. Measured on 2026-12-22: about 61 KB/s, against about 16 MB/s direct. Training sends little,
  so it still works, but a rank 32 adapter (70 MB) takes about 20 minutes. If the friend's network
  can't connect directly, our own relay is worth reconsidering.
- **One dependency:** `iroh==2.0.0`, hash-pinned, about 6 MB.

## Measured on one Mac (2026-12-22)

Both ends on an M2 with 8 GB, in separate processes, `iroh==2.0.0`. This is why iroh stays in Python, and why downloads resume.

| Check | Result |
|---|---|
| A 50-step job, connection killed at step 20 | Every step applied once; first and final loss the same, to the last digit, as without iroh |
| Connection killed mid-job | Back in 5 ms, each step applied once |
| One side frozen for 35 s | The job waited, then carried on |
| Connecting by ID, the first time | 0.7–1.7 s; the host is online 3–4 s after start |
| Direct | Under 1 ms added per request, 15–18 MB/s |
| Through a public relay | About 100 ms per request, **61 KB/s both ways**. The connection itself managed 71 Mbps, so that's the relay's limit |

## Commands

```
uv run --project python python -m postlab.link                         # renter helper, JSON lines on stdin
uv run --project python python -m postlab.engine --key-file K --identity-file I
uv run --project python pytest python/tests/tunnel -q                     # tunnel tests, no internet
uv run --project python pytest python/tests -q -m relay                # real public relay, by hand
```

## Structure

```
python/src/postlab/tunnel/   endpoint.py (bind, identity, relay setting) · streams.py (stream ⇄ socket) · internet.py (is there a way out?)
                          accept.py (host) · dial.py (renter) · people.py (who may in) · peers.py (who's online, messages)
                          host.py (the engine's side) · ways.py (the Macs of one run reach each other)
python/src/postlab/link.py            the helper process
```
`tunnel/` never imports PyTorch. iroh types never leave `tunnel/`, and `test_borders.py` checks that nothing else imports iroh.

## Testing

- **Fast, no internet:** two endpoints on loopback with relays off. Bodies of 0 B and 32 MB, several
  streams at once, half-close, wrong key gives `401`, unknown ALPN refused, connection killed
  mid-request then retried once, the limits above.
- **The tests of retries and downloads** also run through the tunnel, by a fixture.
- **By hand:** [the sheet for real Macs](../docs/two-mac.md).

## Success criteria

1. Two connected Macs on different networks (one on a phone hotspot): train 50 steps, download, Try it, Finish.
2. The host moves from Wi-Fi to a hotspot while idle, and is still there.
3. A 30 s network drop mid-job doesn't fail the job.
4. From another machine on the network, no PostLab TCP port is open.

## Boundaries

- **Always:** keep the engine's HTTP on loopback; check who's calling before the first request.
- **Ask first:** a different relay or lookup provider; publishing IP addresses to the lookup server.
- **Never:** put a key or identity in arguments, logs or lookup records.
