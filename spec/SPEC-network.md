# Spec delta: network over iroh (0.3)

Status: **approved** 2026-12-22. Module id: `network`. Changes SPEC-engine (Listening address),
SPEC-sdk (constructor), SPEC-app-host (pairing) and SPEC-app-window (Connect a friend). Everything
not named here is inherited.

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
`postlab/http/1`. The key check and idempotency
keys don't change, and the HTTP API gains only resumable downloads (below).

**Host side (`postlab.engine`)**
- Listens on `127.0.0.1` only. `--bind-lan` and Tailscale detection are deleted.
- `--identity-file <path>` turns iroh on. Without it (Self-test, tests) there is no outside access.
- The identity is a 32-byte secret key, made once and kept in the Keychain (account
  `host-identity`), passed as a `0600` key file like the pairing key. Its public half is the host's
  **endpoint ID**.
- `engine_ready` keeps its fields and still comes as soon as loopback accepts. A new event
  `network` (`endpoint_id`, `online`, `relay`) follows, and again on each change.
- Limits on strangers, who can dial an ID but have no key: 32 connections (each PostLab that has this Mac on its
  list keeps one open, SPEC-group), 32 streams each. When one more
  arrives, the connection idle longest gives way; if all are busy, it's refused. A stream that hasn't sent a
  whole request header in 10 s is closed, and nothing reaches the engine before that.

**Losing the network** (0.4.1): every 2 seconds the host looks whether this Mac has a route to the
internet (it sends nothing for that). Without one it says so, whatever iroh says about its relay, and on
any change it tells iroh, which then reconnects at once.

**Renter side (`postlab.link`)**, one long-lived helper run by the app while any host is paired:
- Reads JSON lines on stdin, like `recipes.chat`: `{"cmd":"open","id":"<endpoint id>","port":0}` and
  `{"cmd":"close","id":…}`.
- Answers on stdout: `{"event":"link_open","id":…,"port":p}`, and `{"event":"path","id":…,
  "kind":"direct"|"relay"|"none","rtt_ms":…}` on each change.
- Listens on `127.0.0.1` only. It never sees a pairing key in its arguments or its messages; the key
  is in the HTTP header, as today.
- If a connection dies it closes that host's local sockets at once, so the SDK's existing 60 s retry
  starts, and dials again for the next one.
- Loopback ports change between launches, so a job's `job.json` records the host's endpoint ID, and
  Try it and Finish find the host by that instead of by address.
- If the helper itself dies, the app restarts it and asks for the same port back.
- Its own identity is new on every start. Renters are recognised by the pairing key, not by identity.

**Pairing code:** `postlab://pair?n=<endpoint id>&k=<key>`.
- It keeps working when the host changes network. Only **New key…** ends it.
- A 0.2 code (`h=`) says: "This code is from an older PostLab. Update PostLab on the other Mac, then
  copy a new code."

**SDK:** `ServiceClient("postlab://pair?…")` dials the host itself, with no app running.
`base_url="http://…"` with `api_key=` still works, for loopback and tests.

**Adapter downloads resume.** `GET /weights/archive` accepts `Range`, and the SDK continues from the
last byte it has. Its 60 s retry budget starts again whenever bytes arrive. Before, the budget counted
from the start of the request, so any drop after the first minute of a download failed the job. A new progress
event, `download {done_bytes, total_bytes}`, lets the app show it.

**App**
- **Connect a friend** loses the network picker: **Copy pairing code**, and one line of state:
  "Reachable from anywhere", "Connecting…", or "No internet connection: a friend can't reach this Mac".
- **Add host** loses the typed address and gains a **name**, because hosts were listed by address until
  now. It's prefilled with the chip and memory once the host answers, can be changed later, and stays on
  the renter's Mac. Hosts shows **Direct** or **Through a relay (slower)**.
- A host paired in 0.2 stays listed as "Pair again: PostLab now connects a new way". An unfinished
  0.2 job must be finished in 0.2.1 first; the release notes say so. The host frees itself after 30 minutes.
- Error texts that mention Tailscale are rewritten.

## Privacy: what others can see

- **iroh's lookup server** (`dns.iroh.link`): the host's endpoint ID and its relay's address.
- **A relay:** both IP addresses, times and amount of data. Never contents: encryption is end to end.
- PostLab sends neither the Mac's name, nor its specs, nor the key to either of them.
- Share this Mac says it in one line: "Your friend connects by an encrypted link. If it can't be
  direct, it passes through a relay that can't read it."

## Costs we accept

- **Pairing needs internet on both Macs**, even side by side on one Wi-Fi. The data still goes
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
                          accept.py (host) · dial.py (renter) · code.py (pairing codes)
python/src/postlab/link.py            the helper process
spec/fixtures/pairing_codes.json      good and bad codes, read by Python and Rust
```
`net/` never imports PyTorch. iroh types never leave `net/`.

## Testing

- **Fast, no internet:** two endpoints on loopback with relays off. Bodies of 0 B and 32 MB, several
  streams at once, half-close, wrong key gives `401`, unknown ALPN refused, connection killed
  mid-request then retried once, the limits above.
- **The existing SDK and engine tests** also run through the tunnel, by a fixture.
- **By hand:** the two-Mac sheet, rewritten for 0.3.

## Success criteria

1. Two Macs on different networks (one on a phone hotspot), neither with Tailscale: paste a code,
   train 50 steps, download, Try it, Finish.
2. The host moves from Wi-Fi to a hotspot while idle, and the same code still works.
3. A 30 s network drop mid-job doesn't fail the job.
4. On one Wi-Fi with a direct path, the 50-step job takes at most 10% longer than over 0.2.1's LAN.
5. From another machine on the network, no PostLab TCP port is open.
6. No "Tailscale", "LAN" or `--bind-lan` left in code or interface.

## Boundaries

- **Always:** keep the engine's HTTP on loopback; check the pairing key on every request, however it arrived.
- **Ask first:** a different relay or lookup provider; publishing IP addresses to the lookup server.
- **Never:** put the pairing key or identity in arguments, logs or lookup records (PostLab's own list has the key
  since 0.5: SPEC-group); accept a request because of who dialed.
