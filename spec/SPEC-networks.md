# Spec: networks — V1

Status: **draft, waiting for the user's approval**. Module id: `networks` ([map](capability-map-0.6.md)). Replaces the one list for everybody in
[SPEC-group](SPEC-group.md). Its rule that Macs find each other by themselves stays, inside each network.

## Objective

Anyone can create a network and invite people they know. Inside it, all Macs find each other and show who's idle. Networks
never see each other or mix.

## Already shown to work (2026-12-28, throwaway code, one computer)

- A host sees the identity of whoever connects, before anything is sent. A member got in and a stranger was turned away.
- One Mac's key can sign the member list, and a changed list is noticed.

Not tried: the same with real Macs in different homes, or signing from the app's Rust side.

## Creating and joining

It works like a WhatsApp group or a Discord server (the user, 2026-12-28): you're invited once, and then you're in.

**Create a network:** give it a name, such as "Srujan's lab", and say what you're called in it. You're its owner, and get an invite link.

**Invite people:** send the link once, to one person or a whole group chat.
1. Whoever opens it sees "Join Srujan's lab?", types their name and presses **Join**. Without PostLab, the page offers the download first.
2. The owners get a notification: "Rahul joined, with an Apple M1 Pro, 16 GB".
3. **That's the only time anyone does anything.** From then on PostLab sees which Macs are idle and uses them, for every run.

- The owner's Mac needn't be on when somebody joins.
- A link works for 7 days and for any number of people. **New link** ends the old one at once. People who are already in stay in.
- Owners can make others owners, who can then invite too. The page advises having two, so one lost Mac locks nobody out.

**Leaving and removing:** a removed member's runs on the network's Macs stop and their data there is deleted. Macs that are online do it within
a minute, the others before they lend again. The last owner has to name another one, or delete the network.
Removing someone also ends the current link, so they can't walk back in with it.

**One network at a time** in this version (agreed 2026-12-28). Changing means leaving one first.

## Inside a network

Every Mac in it is on the **Macs** page (today's Hosts), without anyone adding it:

| Shown as | Means |
|---|---|
| Idle | Lending, and nothing is running on it. Runs go here |
| Training | With whose run, and for how long |
| On battery | Lending, but waiting for power |
| Not lending | Its owner has turned it off |
| Offline | Can't be reached |

- Each Mac shows its person's name, chip, memory, and whether the connection is direct.
- **PostLab still picks the Macs,** one or many. This page is for seeing, not for choosing.
- Someone can be a member and lend nothing.
- Without a network, PostLab shows **Create a network** and **Join one**. This Mac lends to nobody, and Self-test still works.

## What "never mixes" means

- A Mac accepts connections only from members of its own network. Anyone else is cut off before they can ask anything, even if they
  know its ID.
- Nobody outside can see a network's members, Macs or runs, or that it exists.
- **The service can't add anyone.** It never gets the secret part of the link, and each Mac checks for itself that a new member had it.
- Being in belongs to that one Mac. After joining there are no keys to pass on.

**What it doesn't protect from:** members, and a link that's passed on. The owner of a Mac that works on your run could read your examples, and
anyone with the link can join while it works. The page says both. A member still can't run code on your Mac, only PostLab's own training.

## How it's built

- **Each Mac has two lasting identities,** one for lending and one for using others, since those are two programs. Today the second is new at
  every start, so hosts can't recognise it. Both are in the Keychain.
- **The member list** is a series of signed entries: created, link made, link ended, joined, made owner, removed, left. Each is signed by someone who
  was allowed to at that point, back to the creator. Every Mac keeps a copy and checks all of it.
- **An invite link** is an `https` address, so chat apps make it clickable. It carries the network's ID and a secret after the `#`, which browsers
  never send. An owner signs the link's public half into the list; whoever joins signs their own entry with the secret.
  The page opens PostLab, which needs macOS to know its links (Tauri's deep-link plugin, a new dependency). Pasting the link works too.
- **Macs of one network may connect to each other,** since each can check the other's membership. The modules that use many Macs for one run rely on this.
- **`service/`:** one Durable Object per network, instead of one for everybody. It keeps the entries, and serves the join page. Requests
  to it are signed by the Mac, which replaces today's tokens and closes the weakness SPEC-group names.
- **Who's idle is asked from Mac to Mac,** as today. The service is asked only for changes to the list, every 15 minutes and at start; Macs that
  are connected tell each other at once.
- **`net/accept.py`** checks the caller against the list. The host then gives each member a key of their own for the engine, so the engine knows whose
  run it is and one member's key can be ended alone. People never see these keys.
- At most 50 Macs in a network.
- **Cost:** free. Each Mac makes about 100 requests a day instead of 1,440, so the free plan's 100,000 a day is enough for about 1,000 Macs.

| The service knows | It never gets |
|---|---|
| The network's ID, its Macs' IDs, who joined when | Runs, examples, models |
| Which PostLab ID made or ended a link | People's names, the network's name, who's idle, chips, memory |

**Considered instead**

| Option | Why not |
|---|---|
| Asking to join by name, and an owner letting you in | One more step for both sides; a link, sent once, is what people know |
| A link for each person | Nobody can post it in a group chat |
| One network for everybody, with friends marked | It isn't isolated: one mistake and strangers use your Mac |
| No service at all | A Mac that's new has nobody to ask |

## Coming from 0.5

The list for everybody ends. After the update PostLab asks once to create or join a network. Runs already going finish. The old service is
switched off once both of today's Macs have moved.

## Testing

- **Isolation, with real engines and iroh:** three networks of several Macs on one computer. No request of any kind from one reaches an engine of the other,
  also with a known ID, an old key, or a removed member's identity.
- **The list:** a forged, reordered, cut-off or repeated entry; an entry by someone who's no longer an owner; two owners acting at once.
- **A dishonest service** that adds a member, or swaps the network for another: refused.
- **Links:** ended, run out, damaged, used twice by one Mac, opened by someone who's already in a network.
- **Many Macs:** 50 members in one network, 20 of them coming and going, simulated on one computer.

## Success criteria

1. Five people open the same link and are in within a minute each. All see all Macs with the right state.
2. After that, no run needs anything from anyone: a week later one starts on Macs that happen to be idle.
3. A run started in one network never goes to a Mac of another, nor is shown there.
4. A removed member can't reach any online Mac a minute later.
5. With the service down, everything inside a network still works, except joining.

## Boundaries

- **Always:** check membership at the connection, before the engine; show members whose run is on their Mac.
- **Ask first:** deploying the service; switching off the old one.
- **Never:** let the service decide who's a member; write an invite's secret to a log or send it to the service.

**Known weakness:** a dishonest service could hide a removal from Macs that aren't connected to an owner's Mac, or accept a link after its 7 days.

## Out of scope (deferred)

Several networks at once, finding or advertising networks publicly, limits per person, approving each
new member, telling whether someone is at the keyboard.
