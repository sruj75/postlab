# Spec: tunnel

Status: **approved** 2026-12-22 and 2026-12-29, as it is now 2027-01-02. Module id: `tunnel` ([map](capability-map.md)). The way from Mac to Mac, over iroh: calls, messages and who's there. Who may use whose Mac,
and how people get connected, is in [SPEC-connections](SPEC-connections.md).

## Objective

One Mac reaches another from any network. Nobody installs anything else, picks a network or sees an IP address, and nothing travels unencrypted. Who's online shows at once.

```
your Mac                                                           another Mac
gateway / app ─HTTP─▶ 127.0.0.1:p  link ══iroh, encrypted══▶ engine's iroh endpoint ──▶ 127.0.0.1:8790
                       (postlab.link)   direct, or via a relay    (same process)          (same HTTP API)
```

`tunnel/` is the only code that imports iroh. It never imports PyTorch, and knows nothing about training.

## Calls

One QUIC stream carries one HTTP connection, byte for byte (`postlab/http/1`).

**The Mac that lends** (`postlab.engine`)
- Listens on `127.0.0.1` only. `--identity-file` turns iroh on. Without it there's no way in from outside.
- The identity is a 32-byte secret key, made once and kept in the Keychain (`host-identity`), passed as a `0600` file. Its public half is the Mac's **ID**.
- `tunnel/accept.py` looks up the caller's ID, which iroh has checked, and closes the connection before the first request if it isn't one of the user's connections. The app gives it that list (`PUT /v1/people`).
  Until then nobody is let in, and whoever is taken off it is cut off at once. `people.py` tells the engine who each connection belongs to. So there are no keys between people: the engine's key is only for
  programs on the same Mac.
- **Limits:** any number of connections from Macs we know. Those that haven't shown yet which Mac they are count, up to 320, and then the oldest of them goes. 32 streams each. A stream that hasn't sent a whole
  request header in 10 s is closed, and nothing reaches the engine before that. Each connection takes two open files, and macOS gives an app 256, so the engine and `link` ask for 10,240.

**Your Mac** (`postlab.link`), one helper that runs as long as PostLab does
- Reads JSON lines on stdin: `{"cmd":"open","id":"<Mac ID>","port":0}` and `{"cmd":"close","id":…}`, and answers on stdout: `{"event":"link_open","id":…,"port":p}`. All its commands and events are in `link.py`.
- If a connection dies it closes that Mac's local sockets at once, so the 60 s of retries start, and dials again for the next one. If the helper itself dies, the app restarts it and asks for the same ports.
- Ports change between launches, so a job records the other Mac's ID, and is found by that.
- It has a lasting identity of its own (`link-identity`), by which other Macs recognise this one.

**Losing the network:** every 2 seconds each side looks whether this Mac has a route to the internet, and sends nothing for that. On any change it tells iroh, which then reconnects at once.

**Downloads resume** from the last byte, and the 60 s of retries start again whenever bytes arrive.

## Who's there

The engine stops with sharing off. So `postlab.link` listens as well, for as long as PostLab is open, and without PyTorch. **Each pair of Macs keeps one connection open,** with both able to talk.

| What happens | What PostLab does |
|---|---|
| A Mac comes online or wakes | It contacts everybody it knows, all at once. Those who are off needn't be asked again: they'll do the same |
| Idle, training, on battery, sharing on or off | It tells everybody at once |
| Nothing | One of the two sends an empty packet every second, and the other's network answers it by itself. **After 3 seconds without one it's Offline** |
| It goes to sleep or quits | macOS says so before, so it says goodbye |
| Another network | iroh moves the connections, and it contacts whoever wasn't there |
| It crashes, or the Wi-Fi is gone | The 3 seconds above |
| Anything that was missed | Every minute it tries again whoever it has no connection to |

- **The app knows the state, the helper only carries it.** What it says to each can differ: only they hear that the run is theirs. With sharing off it says nothing about this Mac, and still hears others.
- **A run never ends because of this.** It has its own way of waiting and carrying on.

**Messages** (somebody pressed a link, the answer, a new card, a goodbye) go the same way. They count as delivered once the app there **has saved them** and said so. They're signed and sealed, are kept until they're
delivered, and go in order.

**Strangers** reach one thing: they can hand over one message of at most 4 KB, and only an open invitation makes it count. The secret is checked first. At most 5 at a time, each with 10 seconds, and never in the
place of somebody we know.

**What they say to each other** (`tunnel/peers.py`):

| | |
|---|---|
| Two entrances, on the helper's ID | `postlab/people/1` for Macs we know, `postlab/invite/1` for strangers. The engine keeps its own |
| Between two we know | One stream, one JSON line each: `state` (everything the Network page shows of a Mac, or nothing with sharing off), `message` with a number, `took` with that number and `saved`, `ended`, `used` or `later`, `bye` |
| From a stranger | One `message`, one `took`, then it's closed |
| App to helper | `peers` (the Macs we know), `say` (the state for each), `send` (a message to one that's there), `ask` (one to a Mac that may not know us, for as long as it takes) and `stop`, `took` and `answer` (what became of theirs), `sleep`, `wake` |
| Helper to app | `listening`, `peer` (there or gone, direct or relay), `state`, `message`, `stranger`, `took`, `asleep` |

A line it doesn't know is passed over, so versions can differ. At most 8 KB each, and 5,500 characters for a sealed message.

## One run on many Macs

Rahul and Priya are both connected with you, but not with each other. When a run of yours uses both their Macs, these have to talk directly (`tunnel/ways.py`).

- **Your PostLab tells each of them who the others are.** It's connected with both already. So there's nothing that could be forged, stolen or passed on, as with a signed pass.
- A Mac lets a stranger in only if the owner of the run that's on it right now, one of its own connections, named that Mac. **It allows handing over pieces of that run, and nothing else.** It ends with the run, or
  as soon as either of them disconnects from you.
- **Only by a direct way.** A run's pieces are gigabytes, and iroh's relays aren't there for that. Without one the two don't train together: your PostLab says so and goes on without. If they lose it in the middle
  of a run, they look for one for 2½ minutes, then the run goes on without one of the two.
- A Mac never calls an address because a request says so, only a Mac by its ID.
- They see each other's Mac ID and internet address, not names. **Share this Mac** says this can happen.

## Privacy: what others can see

- **iroh's lookup server** (`dns.iroh.link`): a Mac's ID and its relay's address. **A relay:** both IP addresses, times and amount of data, never contents: encryption is end to end. Both could guess who is connected
  from which Macs talk.
- PostLab sends neither the Mac's name, nor its specs, nor a key to either of them.

## Costs we accept

- **It needs internet on both Macs,** even side by side on one Wi-Fi. The data still goes directly between them.
- **Public relays** are for development and testing by iroh's own description: speed-limited, with no uptime promise. If friends' networks often can't connect directly, our own relay is worth reconsidering. It would
  be a setting (`--relay`), not a rebuild.
- **One dependency:** `iroh==2.0.0`, hash-pinned, about 6 MB. It stays in Python: in the app itself, in Rust, it would be a second copy of what works.

## Measured

**Calls, both ends on an M2 with 8 GB** (2026-12-22):

| Check | Result |
|---|---|
| A 50-step job, connection killed at step 20 | Every step applied once; first and final loss the same, to the last digit, as without iroh |
| Connection killed mid-job | Back in 5 ms, each step applied once |
| One side frozen for 35 s | The job waited, then carried on |
| Connecting by ID, the first time | 0.7–1.7 s; the host is online 3–4 s after start |
| Direct | Under 1 ms added per request, 15–18 MB/s |
| Through a public relay | About 100 ms per request, **61 KB/s both ways**: a rank 32 adapter (70 MB) takes about 20 minutes. The connection itself managed 71 Mbps, so that's the relay's limit |

**Who's online, the real app on a clean Mac in a virtual machine** (2026-12-30), as another Mac saw it:

| On that Mac | Seen after |
|---|---|
| First start with an invitation, install done | Connected in 9 s, usable after 30 s: PyTorch loads for the first time |
| Its network goes, for 40 s | Offline after 2.7 s; back 0.7 s after the network |
| It's frozen for 20 s | Offline after 3.9 s; back 0.1 s after it goes on |
| PostLab quits, and is opened again | Offline after 0.5 s; back after 9 s |
| The whole Mac crashes, and is started again | Offline after 2.9 s; back 50 s after the start, by itself |

Over iroh's public network with 12 pretend Macs on one computer, a change took 2 ms plus the way there, and a Mac that quit was gone after 0.3 s, one that crashed or froze after about 3 s. In 10 minutes, with two real trainings beside them, nobody ever looked offline. Not tried: real sleep, which a
virtual Mac can't do, and two homes.

**What the helper costs** with that many Macs connected, the same on battery. ("Still here" as a line of text each way took 5% with 50.)

| Macs | Of one core | Memory |
|---|---|---|
| 1 | 0.05% | 46 MB |
| 50 | 0.5% | 25 MB |
| 300 | 3.8% | 66 MB |

The engine with 300 connections: 50 MB more memory, 2% of one core.

## Structure

```
python/src/postlab/tunnel/
  endpoint.py (bind, identity, relay) · streams.py (stream ⇄ socket) · internet.py (is there a way out?)
  accept.py, host.py (the Mac that lends) · dial.py (yours) · people.py (who may in)
  peers.py (who's online, messages) · ways.py (between Macs of one run)
python/src/postlab/link.py   the helper process
```

## Testing

- **Fast, no internet:** two endpoints on loopback with relays off. Bodies of 0 B and 32 MB, several streams at once, half-close, a wrong key, an unknown protocol, a connection killed mid-request then retried once,
  the limits above. The tests of retries and downloads also run through the tunnel.
- **Who's online,** with real iroh: starts, quits, is killed, is frozen for 10 and for 60 seconds, loses its network, both contact each other at once, the helper dies. During a training step that keeps the Mac busy,
  nobody may look offline.
- **Messages:** the other Mac off, the app gone before it saved, sent twice, months later, in the wrong order.
- **Strangers:** without an invitation, with a full one, too much, too slowly, 100 at once, and asking for anything else.
- **Many:** 100 connections, 20 of them coming and going, simulated on one computer.
- **By hand:** `pytest -m relay` with a real public relay, and [the sheet for real Macs](../docs/two-mac.md).

## Success criteria

1. Two connected Macs on different networks (one on a phone hotspot): train 50 steps, download, Try it, Finish.
2. The host moves from Wi-Fi to a hotspot while idle, and is still there.
3. A 30 s network drop mid-job doesn't fail the job.
4. From another machine on the network, no PostLab TCP port is open.
5. Between two homes: a Mac that comes online or wakes shows within 5 seconds of having internet, a change within 1, quitting or sleeping within 2, a crash or lost Wi-Fi within 5. No request goes to a server of ours,
   because there is none.

## Boundaries

- **Always:** keep the engine's HTTP on loopback; check who's calling before the first request.
- **Ask first:** a different relay or lookup provider; publishing IP addresses to the lookup server.
- **Never:** put a key or identity in arguments, logs or lookup records; pass news on through other people's Macs: they'd learn who knows whom.
