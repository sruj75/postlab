# Spec: connections — V1

Status: **approved** 2026-12-29, part of 0.6 ([plan-0.6](../tasks/plan-0.6.md), Phase 5). Module id: `connections` ([map](capability-map-0.6.md)). Replaces the earlier draft `networks` (groups with
owners and invite links), and the one list for everybody in [SPEC-group](SPEC-group.md). Tech stack and code style as in
[SPEC-desktop](SPEC-desktop.md), [SPEC-network](SPEC-network.md) and [SPEC-engine](SPEC-engine.md).

## Objective

You connect with people you know, as on LinkedIn: one asks, the other accepts. From then on PostLab uses each other's idle Macs by itself. You only
ever use the Macs of your **direct** connections, and only they can use yours. More connections, more compute.

**Decided by the user on 2026-12-29:** connections instead of groups, and every request has to be accepted.

## Assumptions to correct

1. A connection works both ways: each may use the other's Macs. Whoever doesn't want to lend turns sharing off, for everybody at once.
2. A person can have several Macs, up to 6, and connects once for all of them.
3. No accounts and no login. People are recognised by an ID their PostLab makes.
4. No group links in this version.

## Connecting

**Your link** is on the Connections page, and is shown when PostLab is set up. It may be posted anywhere: it only lets people ask.

1. Rahul opens your link. PostLab asks "Connect with Srujan?", he types his name once and presses **Ask to connect**. Without PostLab, the page
   offers the download first; after that he opens the link again, or pastes it.
2. You get a notification: "Rahul wants to connect". A click opens the Connections page, with **Accept** and **Decline** beside the number to compare.
3. You accept. **That's the only time anyone does anything.** PostLab then sees which Macs are idle and uses them, for every run.

- Neither Mac needs to be on when the other acts. A request waits for 30 days.
- **Names can't be checked.** So both sides show the same 6-digit number with a request, and the page says: "Not sure it's Rahul? Ask them for their number".
- Declining isn't told to the other side: they keep seeing "Waiting for an answer".
- Two people who ask each other are connected at once.
- **New link** ends the old one and drops requests nobody has answered. Connections stay.
- At most 50 connections.

**Disconnecting:** either side can, at any time, without the other's agreement.
- Your Macs refuse them at once, stop their run and delete its data.
- Their Macs do the same with yours as soon as they hear of it. If a run of yours is on one, PostLab says so before you disconnect.
- To connect again, somebody has to ask again.

**Your other Macs:** **Add another Mac** makes a link that works once, for 10 minutes. Open it on that Mac and confirm the same number on both. Everyone you're connected
with then has it too, and your own Macs can use each other. The Mac you started on is your **main Mac**: requests are answered and Macs added or removed there.
Up to 6. What a Mac was connected with by itself ends when it's added. It can also take itself out.

## The Connections page

Replaces Hosts. Requests come first, then people, each with their Macs:

| Shown as | Means |
|---|---|
| Idle | Lending, and nothing is running on it. Runs go here |
| Training | Busy. With whose run only if it's yours |
| On battery | Lending, but waiting for power |
| Not lending | Its owner has turned it off |
| Offline | Can't be reached. It stays on the page |

- Each Mac shows its chip and memory, and whether the connection is direct.
- **PostLab still picks the Mac.** This page is for seeing, not for choosing.
- With no connections, the page shows your link and nothing else. This Mac then lends to nobody, and Self-test still works.
- **Share this Mac** says "Your connections can use this Mac" instead of "anyone who uses PostLab", and names whose run is on it.

## Who sees what

| | Your connections | Their connections | The service |
|---|---|---|---|
| Your name | Yes | No | No |
| Your Macs: chip, memory, whether they're idle | Yes | No | No |
| Who else you're connected with | No | No | No |
| Examples and models of a run | Only the owner of a Mac that works on it | Only as in "One run on many Macs" | No |

**What it doesn't protect from,** said on the page:
- **The owner of a Mac that works on your run could read your examples.** They're encrypted on the way, but a Mac has to open them to train. We make it hard:
  PostLab keeps examples in memory, and never writes them to a file or log there. We say "hard to read", never "can't be read".
- Connected Macs learn each other's internet address.
- A connection still can't run code on your Mac, only PostLab's own training.

## One run on many Macs

Rahul and Priya are both connected with you, but not with each other. When a run of yours uses both their Macs, these have to talk directly.

- **Your PostLab gives them a pass for that run.** It names the run and the Macs in it, is signed by the Mac you work on (which is on your card), and lasts an hour, renewed while the run goes.
- A Mac lets a stranger in only if the pass is from one of its own connections, names both Macs, and that run is on it right now.
- **It allows handing over pieces of that run, and nothing else.** No other request reaches the engine.
- It ends with the run, or as soon as either of them disconnects from you.
- They see each other's Mac ID and internet address, not names. **Share this Mac** says this can happen.

The pass is agreed here and **built with the first module that needs it** (`rl`, `shared-batches` or `split-model`). One run on one Mac doesn't.

## How it's built

- **IDs:** a person's ID is a key pair, kept in the main Mac's Keychain. Each Mac has two lasting ones, for lending and for using others, since those are two
  programs. Today the second is new at every start (`net/dial.py`), so a host can't recognise it.
- **A card** says which Macs are a person's. It's signed with the person's key and numbered; the highest number counts. Every Mac on it has signed that it belongs
  there, so nobody can put somebody else's Mac on their card. It also says which of them are lent out right now. Connections keep each other's card.
- **The 6-digit number** is made from both people's IDs, slowly: someone in between who wants the same number on both sides needs hours of computing. It's a good
  check, not a proof; no short number can be.
- **Each Mac keeps its own list of connections.** There's no shared list, no owner, and nothing to agree on between more than two people.
  Your other Macs get theirs from your main Mac, by the same sealed messages: only what changed, or everything if one hasn't read the last. They never get your key.
- **`net/accept.py`** looks up the caller's ID, which iroh has checked, and closes the connection before the first request if it isn't on a card we hold.
- **The app reads the cards, the engine doesn't.** The app gives it a list, Mac ID to person ID (`PUT /v1/people`). Until then nobody is let in, and
  whoever is taken off it is cut off at once.
- **No keys between people.** The network side and the engine are one program, so it tells the engine who each connection belongs to (`net/people.py`). The engine's key
  is then only for programs on the same Mac. (In 0.5 everybody shares one key, and the engine can't tell people apart.)
- **Signing and sealing:** `ed25519-dalek` and `crypto_box`. An ID is enough to seal a message for its owner, so there's no second key to hand around.
- **Every session and saved state belongs to a person.** For anybody else it doesn't exist, also with the right ID.
- **`/v1/info`** also gives PostLab's version, which `pick.rs` needs and gets from the old list today. How it picks doesn't change.
- **320 open connections (`accept.py`)**: 50 people with up to 6 Macs each, and some that come back before their old one has timed out. Measured with 300: 50 MB more memory,
  2% of one core. Each takes two open files, and macOS gives an app 256, so the engine and `link` raise that for themselves.

**The service** (`service/`) becomes a set of mailboxes, one Durable Object per person, opened by their main Mac:
- It takes sealed messages: a request, an answer, a new card, a goodbye. Each goes straight from Mac to Mac if both are on, and through the mailbox otherwise.
- Only the receiving Mac can open or fetch them. They're deleted once fetched, or after 30 days, and a mailbox nobody has opened for 90 days is deleted as well.
  At most 100 requests wait, and apart from them 100 other messages, 10 from each connection, of 4 KB each.
- A request needs the current link. Everything else needs a stamp that each connection got when it was accepted, and loses
  when it ends, so strangers can't fill a mailbox.
- **It can't connect anybody.** Each Mac checks the signatures itself, with the ID from the link.
- It also serves the page behind the link. The ID is after the `#`, which browsers don't send.
- A Mac looks every 5 minutes, and every 10 seconds while the Connections page is open. That's about 300 requests a day, so the free plan's 100,000 is enough
  for about 300 Macs.

| The service knows | It never gets |
|---|---|
| Person IDs and internet addresses, when a message arrives, how many stamps a mailbox has | Names, Mac IDs, who asked whom, who's idle, runs, examples, models |

Someone who watched it closely could guess who's connected from the times and internet addresses.

**New dependencies:** Tauri's deep-link plugin, Apple's own framework for notifications (Tauri's plugin uses one that Apple gave up), and a small library for signing and sealing in the Rust core.

**Considered instead**

| Option | Why not |
|---|---|
| Groups with owners (the draft before this) | Lets in people you didn't choose; needs signed member lists, owners and one group at a time |
| Connecting as soon as the link is opened | A link that's passed on would hand strangers your Mac |
| Using connections of connections | You'd lend to people you don't know |
| Bringing connections over from LinkedIn or X | LinkedIn only gives them to approved developers, X charges for each, and most aren't people you'd lend to |
| No service at all | Both Macs would have to be on at the same moment to connect |

## To try before building

Shown to work on 2026-12-28, on one computer: a host sees who's calling and turns a stranger away; a signed list that was changed is noticed. And on 2026-12-29: a card
signed in Rust checks out in Python under the same ID that iroh reports, and can be sealed with that ID alone; the engine is told who each connection
belongs to, with 8 people at once and none mixed up.

Not tried: the same between two real homes. Only at the end, with the friend's Mac.

## Coming from 0.5

- After the update, PostLab shows your link and asks for your name. Macs from the old list and hand-paired ones are gone until you're connected.
- The update waits for running jobs, as today, so none is cut off.
- **Pairing codes go,** with **Add host** and **Copy pairing code**, since they'd get around the check. Scripts don't need them: they use the gateway.
- The old service is switched off once today's Macs have moved.
- When this ships, SPEC-group, SPEC-network (pairing), SPEC-app-window (Hosts, Share this Mac) and SPEC-gateway (the host's key) are brought up to date.

## Commands

The service needs Node 22.19 or newer.

```
(cd python && uv run --all-extras pytest tests/net tests/engine -q)
cargo test --manifest-path desktop/Cargo.toml --workspace
(cd desktop && npm test)
(cd service && npm ci && npm test)
```

## Project structure

```
desktop/crates/core/src/connections.rs   requests, cards, my connections; replaces group.rs and pairing.rs
desktop/crates/core/src/hosts.rs         each connection's Macs and their state
desktop/ui/src/pages/Connections.tsx     replaces Hosts.tsx
python/src/postlab/net/accept.py         who may in, and who they are
python/src/postlab/engine/app.py         sessions that belong to a person
service/src/index.ts                     mailboxes and the page behind the link
```

## Testing

- **Isolation, with real engines and iroh:** you, Rahul and Priya, where only you know both. No request from Rahul reaches Priya's engine or the other way round, also with a
  known Mac ID, an old key, or a session ID of yours.
- **Disconnecting:** during a step, with the other Mac off, and both at once. Afterwards nothing gets through and no data is left.
- **Cards:** forged, older than the one we have, or with somebody else's Mac on it.
- **A dishonest service** that swaps an ID, repeats or holds back a message, or makes up a request: nobody is ever connected without an Accept.
- **Links:** ended, damaged, your own, opened twice, by someone you're connected with already; 100 requests at once.
- **Privacy:** a run with a marked example; afterwards the mark is in no file or log of PostLab's on the host, nor in anything sent to the service.
- **Passes** (with the module that builds them): run out, for another run, from someone who isn't a connection, used to ask the engine for something else.
- **Many:** 50 connections with 2 Macs each, 20 of them coming and going, simulated on one computer.

## Success criteria

1. Two people on different networks are connected within a minute of the link being opened, if both are at their Macs.
2. A week later a run starts on a connection's idle Mac, and nobody has done anything in between.
3. Someone who isn't a connection gets no answer from the engine, whatever they know.
4. After disconnecting, your own Macs that are on refuse that person within 5 seconds.
5. A Mac added to a person shows up for all their connections that are on within 5 minutes, without another request.
6. With the service down, everything works except connecting with someone new, and telling Macs that are off about a change.
7. On the Connections page, nobody can see who else a person is connected with, or whose run keeps a Mac busy.

## Boundaries

- **Always:** check who's calling before the engine; ask before connecting; show whose run is on your Mac.
- **Ask first:** deploying the service; switching off the old one; raising the 50.
- **Never:** let the service decide who's connected; use the Mac of a connection's connection, except with a pass; write names, links or cards to a log.

**Known weaknesses**
- **Losing the main Mac** means a new ID, and connecting with everyone again.
- A Mac of yours that's off when you disconnect somebody learns of it when it's back. It looks in its mailbox before lending; if it can't reach the service, it
  lends by the list it has.

## Out of scope (deferred)

| Idea | When |
|---|---|
| One link that connects a whole class or lab | When a group of more than about 10 wants in |
| Signing in with X or LinkedIn, as a "verified" badge | When names people can't check become a problem |
| Stars and standing: who lends more goes first | Module `standing`, once people wait for Macs. Knowing whose run it is, built here, is what it needs |
| Lending to some connections and not others | When somebody asks |
| Moving the main Mac's ID to a new Mac | Before we open to many people |
| Stopping other programs on a host from looking into PostLab's memory | Looked into before `split-model` |
| Profiles, a feed, search, suggested people, "6 connections" | Not planned: they need a service that knows who knows whom |

## Open questions

None that block the plan. The four assumptions at the top are mine to be corrected.
