# Spec delta: network over iroh (0.3)

Status: **approved** 2026-12-22. Module id: `network`. Changes SPEC-engine (Listening address),
SPEC-sdk (constructor), SPEC-app-host (pairing) and SPEC-app-window (Connect a friend). Everything
not named here is inherited.

**Since 0.6 people are connected instead of Macs being paired** ([SPEC-connections](SPEC-connections.md)). This file is still right about the tunnel, losing the network, resumed
downloads and costs. Gone are pairing codes, **Add host** and **Connect a friend**, and what's marked (0.6) here has changed. How Macs know who's online, and the messages between
them, are in SPEC-connections: *From Mac to Mac*.

## Objective

A renter pastes a code and reaches the host from any network. Nobody installs Tailscale, picks a
network, or sees an IP address, and the key never travels unencrypted.

## Current behavior

The engine listens on `127.0.0.1` plus the Mac's Tailscale address, or on every interface with
`--bind-lan`. The code is `postlab://pair?h=<ip>:<port>&k=<key>`. It stops working when the address
changes, and over Wi-Fi the key travels in the clear.

## New behavior

```
renter's Mac                                                       host's Mac
recipe / app ──HTTP──▶ 127.0.0.1:p  link ══iroh, encrypted══▶ engine's iroh endpoint ──▶ 127.0.0.1:8790
                       (postlab.link)   direct, or via a relay    (same process)          (same HTTP API)
```

**The tunnel.** One QUIC stream carries one HTTP connection, byte for byte. Protocol name (ALPN):
`postlab/http/1`. The idempotency
keys don't change, and the HTTP API gains only resumable downloads (below).

**Host side (`postlab.engine`)**
- Listens on `127.0.0.1` only. `--bind-lan` and Tailscale detection are deleted.
- `--identity-file <path>` turns iroh on. Without it (Self-test, tests) there is no outside access.
- The identity is a 32-byte secret key, made once and kept in the Keychain (account
  `host-identity`), passed as a `0600` key file. Its public half is the host's
  **endpoint ID**.
- `engine_ready` keeps its fields and still comes as soon as loopback accepts. A new event
  `network` (`endpoint_id`, `online`, `relay`) follows, and again on each change.
- With `--connections`, which the app always gives (0.6), only Macs of people you're connected with get in. Any other is turned away before its first request.
- Limits: 320 connections (every Mac that may use this one keeps one open), 32 streams each. When one more
  arrives, the connection idle longest gives way; if all are busy, it's refused. A stream that hasn't sent a
  whole request header in 10 s is closed, and nothing reaches the engine before that.

**Losing the network** (0.4.1): every 2 seconds the host looks whether this Mac has a route to the
internet (it sends nothing for that). Without one it says so, whatever iroh says about its relay, and on
any change it tells iroh, which then reconnects at once.

**Renter side (`postlab.link`)**, one long-lived helper that runs as long as PostLab does (0.6). For runs:
- Reads JSON lines on stdin, like `recipes.chat`: `{"cmd":"open","id":"<endpoint id>","port":0}` and
  `{"cmd":"close","id":…}`. Answers on stdout: `{"event":"link_open","id":…,"port":p}`. All its commands and events are in `link.py`.
- These ports are on `127.0.0.1` only.
- If a connection dies it closes that host's local sockets at once, so the SDK's existing 60 s retry
  starts, and dials again for the next one.
- Loopback ports change between launches, so a job's `job.json` records the host's endpoint ID, and
  Try it and Finish find the host by that instead of by address.
- If the helper itself dies, the app restarts it and asks for the same port back.
- It has a lasting identity of its own (Keychain account `link-identity`), and hosts recognise this Mac by it (0.6; before, by the pairing key).

**Direct or through a relay** (0.6): `peer` events say which, and Network shows it.

**Adapter downloads resume.** `GET /weights/archive` accepts `Range`, and the SDK continues from the
last byte it has. Its 60 s retry budget starts again whenever bytes arrive. Before, the budget counted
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
- **One new dependency:** `iroh==2.0.0`, hash-pinned, about 6 MB. It came out on 2026-12-21, wrapping
  the Rust 1.7.0 release. If the spike finds it unstable, 1.2.0 is the fallback.

## Also fixed here: macOS 14

PostLab 0.2.1 says it runs on macOS 14, but its pinned `mlx==0.33.0` has no build for it, so runtime
setup can't succeed there (resolving for macOS 14 fails, for 15 works). **0.3 requires macOS 15**:
`LSMinimumSystemVersion` and the docs.

## Spike first (go or no-go)

Items 1–3 were run on one Mac: see [results](../spikes/iroh-tunnel/RESULTS.md). The two-network part
and item 4 moved to tasks N11 and N9, because they need the real app.

Two processes on this Mac, then this Mac and the friend's on different networks:
1. A 50-step pirate job runs through the tunnel, and the engine still answers `/info` during a step.
2. Killing the connection mid-step: the job carries on, with no step applied twice.
3. Measured: time to connect, added time per step, download speed direct and through a relay.
4. The macOS "find devices on your local network" prompt: does it appear, and does everything still
   work if it's denied?

If the Python package fails 1 or 2, the same `postlab.link` contract is built as a small Rust helper
instead. Nothing above it changes.

## Commands (new)

```
uv run --project python python -m postlab.link                         # renter helper, JSON lines on stdin
uv run --project python python -m postlab.engine --key-file K --identity-file I
uv run --project python pytest python/tests/net -q                     # tunnel tests, no internet
uv run --project python pytest python/tests -q -m relay                # real public relay, by hand
```

## Structure

```
python/src/postlab/net/   endpoint.py (bind, identity, relay setting) · tunnel.py (stream ⇄ socket)
                          accept.py (host) · dial.py (renter) · people.py (who may in) · peers.py (who's online, messages)
python/src/postlab/link.py            the helper process
```
`net/` never imports PyTorch. iroh types never leave `net/`.

## Testing

- **Fast, no internet:** two endpoints on loopback with relays off. Bodies of 0 B and 32 MB, several
  streams at once, half-close, wrong key gives `401`, unknown ALPN refused, connection killed
  mid-request then retried once, the limits above.
- **The existing SDK and engine tests** also run through the tunnel, by a fixture.
- **By hand:** [the sheet for real Macs](../docs/two-mac-0.6.md).

## Success criteria

1. Two connected Macs on different networks (one on a phone hotspot): train 50 steps, download, Try it, Finish.
2. The host moves from Wi-Fi to a hotspot while idle, and is still there.
3. A 30 s network drop mid-job doesn't fail the job.
4. On one Wi-Fi with a direct path, the 50-step job takes at most 10% longer than over 0.2.1's LAN.
5. From another machine on the network, no PostLab TCP port is open.
6. No "Tailscale", "LAN" or `--bind-lan` left in code or interface.

## Boundaries

- **Always:** keep the engine's HTTP on loopback; check who's calling before the first request.
- **Ask first:** a different relay or lookup provider; publishing IP addresses to the lookup server.
- **Never:** put a key or identity in arguments, logs or lookup records.
