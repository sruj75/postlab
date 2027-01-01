# Spec: connections

Status: **approved** 2026-12-29, changed 2026-12-31, as it is now 2027-01-02. Module id: `connections` ([map](capability-map.md)). How people get connected, and who may do what. How their Macs talk is in
[SPEC-tunnel](SPEC-tunnel.md), and which of them a run gets in [SPEC-network](SPEC-network.md).

## Objective

You connect with people you know: you send somebody a link, they press it, and you're connected, also if they first have to install PostLab. Nobody types, reads out or compares anything. From then on PostLab uses each
other's idle Macs by itself. You only ever use the Macs of your **direct** connections, and only they can use yours. More connections, more compute.

**Decided by the user on 2026-12-29 and 2026-12-31:**
- Connections, not groups. Sending the link is the invitation, and there's no second yes from you. No codes and no numbers.
- **One link for many people,** like a Discord invite. Everybody who presses it is connected with you, and not with each other. It works for 1, 7 or 30 days, or **never ends**. Nothing shorter: both Macs have to be on
  before somebody is in. It's for 1, 5, 10 or 25 people, or **no limit**.
- **No limit to connections.** It isn't tried with hundreds of Macs either: if it breaks, it's repaired then.
- **One Mac is one connection.** Somebody with two opens the link on both. **Nobody has a name in PostLab:** others see what macOS calls the Mac, and its chip and memory.
- The welcome page asks nothing. At its very first start, PostLab opens a page in the browser once. That's how an invitation survives the download.
- No server of ours: Macs tell each other everything directly, and who's online shows at once, also after sleep, a crash or lost Wi-Fi.
- With sharing off, a Mac looks offline to others. The page is called **Network**.

**What follows from it**
1. A connection works both ways: each may use the other's Macs. Whoever doesn't want to lend turns sharing off, for everybody at once. Your own other Macs also look offline to each other then.
2. PostLab doesn't know that two Macs are the same person's. To it they're two connections, and each takes a place on a link. Below, "person" means whoever is at that Mac.
3. Whoever presses the link still presses **Connect** once in PostLab. Without it, any web page could connect you to a stranger.
4. Sharing is on for a new install: nobody can use the Mac until you're connected with them.

## Connecting

### Inviting

```
┌─ Invite people ──────────────────────────────────────  ✕ ┐
│ Whoever presses this link is connected with you.         │
│ [ sruj75.github.io/postlab/connect/#1.3qv0…    [ Copy ] ]│
│ Ends in 7 days, for any number of Macs            Change │
│ ──────────────────────────────────────────────────────── │
│ They see this Mac as Srujan's Air          All links (2) │
└──────────────────────────────────────────────────────────┘
```

- **Invite people** on the Network page opens this. While nobody is connected, the same is on the page itself.
- **The link** is the newest that still works. If there's none, one is made, for 7 days and no limit.
- **Change** asks for how long and for how many Macs, and **Get new link** makes one. The others go on working. For "Never" with "No limit" it says: "Anyone who ever gets this link can connect with you, until you
  cancel it."
- **All links** says of each who joined, when it was made and how long it works, with **Cancel link**. That disconnects nobody. A link goes from there when it's full, has run out or is cancelled.
- When somebody has used it, macOS says "Rahul's Mac mini is connected", and they're on the page.
- The Mac's name is in the link: the one under General and About in System Settings, in which macOS often puts a first name. PostLab reads it at its start and after every sleep. If it's a new one, everybody connected
  hears it and your open links have it; those you sent already show the old one.

### Pressing the link

- **With PostLab:** the page in the browser says "Srujan's Air invites you to connect", with **Open PostLab**. PostLab asks: "Connect with Srujan's Air? You can then use each other's Macs while they're idle. You can
  disconnect at any time." **[Connect]** You're on their **Network** page at once. If your Mac is on, they're connected within seconds. If not, you're **Offline** there, and it finishes by itself once both Macs are on.
- **Without PostLab:** the same page offers **Download for Mac**, which starts the download itself, and keeps the invitation in that browser. They install and open PostLab, and it opens the page once more, which hands
  the invitation over. The welcome page asks "Connect with Srujan's Air?" while the install goes on. If that fails, for example in another browser, they press the link again.
- **On a phone:** "Open this on your Mac", with **Send to my Mac** and **Copy link**. It doesn't use the link up.

| When a link doesn't work | What they see |
|---|---|
| As many as it's for have joined | "This invitation is full. Ask for a new one." |
| It has run out or was cancelled, or its maker disconnected them | "This invitation has ended. Ask for a new one." |
| Connected already | "You're connected with Srujan's Air already." |
| Your own link | "That's your own link. Send it to somebody else." |
| Part of it is missing | "This link isn't complete. Copy the whole link." |

Your Mac is what knows this, so they're told once both Macs are on. It then stands in your place on their **Network** page, with **Remove**.

### Limits and ending it

- **Both Macs have to be on at the same time** for anything to get across. Until then the Mac that has something to say keeps it, for as long as it takes.
- **Disconnecting:** either side can, at any time. Your Mac refuses theirs at once, stops their run and deletes its data. Theirs does the same with yours as soon as it hears of it. If a run of yours is on one,
  PostLab says so before.
- **Whoever you disconnect can't come back by a link that was open then.** One you make later lets them in. After installing PostLab afresh they'd be somebody new: only **Cancel link** keeps them out for sure.
- **Whoever leaves by themselves can come back** by the same link, and doesn't take a second place.

## The Network page

One list of the Macs you're connected with, and **Invite people** above it. What can be done with one is behind three dots. What all pages look like is in [SPEC-app](SPEC-app.md).

| Shown as | Means |
|---|---|
| Idle | Lending, and nothing is running on it. Runs go here |
| Training | Busy. With whose run only if it's yours |
| On battery | Lending, but waiting for power |
| Offline | Off, asleep, without internet, or its owner has sharing off. It doesn't say which. It stays on the page |

- **It's live,** with no button to refresh. Each shows what it's called, its chip and memory, and in small print how it's reached, versions and IDs. Where two are called the same, a run says which: "MacBook Pro (Apple
  M4, 24 GB)".
- **PostLab still picks the Mac.** This page is for seeing, not for choosing.

## Who sees what

| | Your connections | Their connections | iroh's public servers |
|---|---|---|---|
| What your Mac is called | Yes | No | No |
| Your Mac: chip, memory, whether it's idle | Yes, while sharing is on | No | No |
| Who else you're connected with | No | No | They could guess it from which Macs talk |
| Examples and models of a run | Only the owner of a Mac that works on it | Only if their Mac works on it too ([One run on many Macs](SPEC-tunnel.md#one-run-on-many-macs)) | No |

**What it doesn't protect from,** said on the page:
- **Whoever gets a link can connect,** also if it was forwarded or posted somewhere. You see who it was, and can disconnect them and cancel the link. A name can be made up. That's the price of having no second yes, and
  why a link ends after 7 days unless you choose otherwise.
- **The owner of a Mac that works on your run could read your examples.** A Mac has to open them to train. PostLab keeps them in memory, and never writes them to a file or log there. We say "hard to read", never
  "can't be read".
- Connected Macs learn each other's internet address, and so could anybody who has a link of yours, also an old one.
- A connection still can't run code on your Mac, only PostLab's own training.

## How it's built

- **IDs:** a person's ID is a key pair, kept in the Keychain. Each Mac has two more, for lending and for using others, since those are two programs.
- **A card** says which Mac is a person's, and what it's called. It's signed with the person's key and numbered; the highest number counts. The Mac has signed that it belongs there, so nobody can put somebody else's
  Mac on their card. Connections keep each other's card, and the app gives the engine the list: Mac ID to person ID.
- **An invitation** is a random secret, kept by the Mac that made it, with its end, its places, who has joined and whom it refuses. The link holds the person's ID, the ID of the Mac to reach, the secret and the name,
  all after the `#`, which browsers don't send.
- **Pressing Connect** sends a sealed, signed message with that secret. If it matches an open invitation, your PostLab accepts at once and notes who it was. Only your Mac decides, one after the other, so there are
  never more than it's for. The same person asking again gets the same answer.
- **Each Mac keeps its own list of connections.** There's no shared list, no owner, and nothing to agree on between more than two people.
- **Signing and sealing:** `ed25519-dalek` and `crypto_box`. An ID is enough to seal a message for its owner, so there's no second key to hand around.
- **The page behind a link** is one plain file on GitHub Pages, and on PostLab's own site once there is one ([backlog](../docs/backlog.md)). It contacts nothing. It's in `page/`.

```
desktop/crates/core/src/connections.rs · card.rs   requests, cards, my connections
desktop/crates/core/src/hosts.rs · link.rs         each connection's Mac and its state; the helper that carries it
desktop/ui/src/pages/Network.tsx                   inviting, and the Macs I'm connected with
page/index.html                                    the page behind a link
```

**Considered instead**

| Option | Why not |
|---|---|
| Groups with owners, or one link that connects everybody who presses it | You'd lend to people you didn't choose |
| Several Macs for one person, with a main one that invites; names that people choose (both built, and taken out) | A link takes many Macs, so the second one opens it as well. Nobody can check a name, and what the Mac is called says enough |
| A short link, like Discord's | It needs a server of ours to look it up |
| Taking the link from the clipboard after installing | macOS asks whether PostLab may, and it would look at what everybody last copied |
| Learning from the download who was invited | macOS keeps no web address for downloads any more |
| Using connections of connections | You'd lend to people you don't know |
| Bringing connections over from LinkedIn or X | LinkedIn only gives them to approved developers, X charges for each, and most aren't people you'd lend to |
| Our own small server for messages to Macs that are off | Two Macs that are never on together can't share compute either |

## Testing

- **Isolation, with real engines and iroh:** you, Rahul and Priya, where only you know both. No request from Rahul reaches Priya's engine or the other way round, also with a known Mac ID, an old key, or a session ID of
  yours.
- **Invitations:** used twice, by two at once, with either Mac off when it's pressed, by 60 people, one more than it's for, after it has run out, ten years later if it never does, cancelled, damaged, your own, from
  somebody you're connected with, both inviting each other, by somebody you disconnected, and by somebody who left. Nobody is ever connected without a link you made and a Connect they pressed.
- **The page:** with PostLab, without it, on a phone, at the first start with and without an invitation. It still contacts nothing.
- **First start:** from an empty Mac to **Start** without a press; with an invitation, connected before the install is done.
- **Disconnecting:** during a step, with the other Mac off, and both at once. Afterwards nothing gets through and no data is left.
- **Cards:** forged, older than the one we have, or with somebody else's Mac on it.
- **Privacy:** a run with a marked example; afterwards the mark is in no file or log of PostLab's on the host.

## Success criteria

1. **With PostLab on both Macs:** from pressing the link to connected in at most 2 presses in the page and PostLab, plus the browser's own question. Nothing is typed. Connected within 5 seconds of pressing **Connect**
   when both Macs are on, on different networks.
2. A week later a run starts on a connection's idle Mac, and nobody has done anything in between.
3. Someone who isn't a connection gets no answer from the engine, whatever they know.
4. After disconnecting, your Mac refuses that person at once.
5. A Mac that's called something else shows so for all its connections that are on within 5 seconds of PostLab's start, without anybody doing anything.
6. On the Network page, nobody can see who else a person is connected with, or whose run keeps a Mac busy.
7. **Without PostLab:** after installing, nobody has to look for the link again, if they use the same browser.
8. A link connects no more people than it's for, and the next one is told once both Macs are on.
9. No page shows a code or a number to compare, or a field to paste one into. A new install gets to **Start** without a question.

## Boundaries

- **Always:** one **Connect** press before anybody is connected; tell the inviter who it was; show whose run is on your Mac.
- **Ask first:** putting the page online; deleting the old list in Cloudflare.
- **Never:** connect anybody without an open invitation; use the Mac of a connection's connection, except for pieces of a run it was told about; write names, links or cards to a log; read the clipboard.

**Known weaknesses:** losing a Mac means a new ID, and connecting with everyone again. If you disconnect somebody who has two Macs, only that one is gone.

## Out of scope

| Idea | When |
|---|---|
| A Share button with WhatsApp, Messages and AirDrop beside **Copy** | Copying is enough to try it |
| Signing in with X or LinkedIn, as a "verified" badge | When names people can't check become a problem |
| Stars and standing: who lends more goes first | Module `standing`, once people wait for Macs |
| Lending to some connections and not others | When somebody asks |
| Moving a Mac's ID to a new Mac | Before we open to many people |
| Stopping other programs on a host from looking into PostLab's memory | Open |
| Profiles, a feed, search, suggested people, "6 connections" | Not planned: they need a service that knows who knows whom |
