# Spec: connections — V1

Status: **approved** 2026-12-29, part of 0.6. Module id: `connections` ([map](capability-map.md)). Changed the same day, after the user had tried it: an invite link connects by itself, with no numbers and no
Accept, and the first page asks nothing. Changed on 2026-12-31: one link is for many people, and there's no limit to how many you connect with. Replaces the earlier draft `networks` and the one list for everybody of 0.5. Tech stack and code style as in
[SPEC-desktop](SPEC-desktop.md), [SPEC-network](SPEC-network.md) and [SPEC-engine](SPEC-engine.md).

## Objective

You connect with people you know: you send somebody a link, they press it, and you're connected, also if they first have to install PostLab. Nobody types, reads out or compares
anything. From then on PostLab uses each other's idle Macs by itself. You only ever use the Macs of your **direct** connections, and only they can use yours. More connections, more compute.

**Decided by the user on 2026-12-29:**
- Connections instead of groups.
- Sending the link is the invitation. The other person presses it, and there's no second yes from you. No codes and no numbers.
- The welcome page with the install steps comes back, without asking for a name or about sharing.
- At its very first start, PostLab opens a page in the browser once. That's how an invitation survives the download.
- No Cloudflare: Macs tell each other everything directly, over iroh, and who's online shows at once, also after sleep, a crash or lost Wi-Fi.
- Connecting needs both Macs on at the same time. Until then the other person is simply **Offline**.
- With sharing off, a Mac looks offline to others.
- The page is called **Network**, in the sidebar too.
- Nobody uses PostLab yet, so nothing is carried over from 0.5.

**Decided by the user on 2026-12-31:**
- **One link for many people,** like a Discord invite. Everybody who presses it is connected with you, and not with each other.
- It works for 1, 7 or 30 days, or **never ends**. Nothing shorter: both Macs have to be on before somebody is in, so a link for an hour could end before that.
- It's for 1, 5, 10 or 25 people, or **no limit**.
- **No limit to connections.** It isn't tried with hundreds of Macs either: if it breaks, it's repaired then.

## Assumptions to correct

1. A connection works both ways: each may use the other's Macs. Whoever doesn't want to lend turns sharing off, for everybody at once.
2. A person can have several Macs, up to 6, and connects once for all of them.
3. No accounts and no login. People are recognised by an ID their PostLab makes.
4. Whoever presses the link still presses **Connect** once in PostLab. Without it, any web page could connect you to a stranger.
5. Your name is your Mac account's full name. You see it beside the invite button, before the first link goes out, and can change it there.
6. Sharing is on for a new install: nobody can use the Mac until you're connected with them.
7. The install (about 200 MB) starts by itself as soon as PostLab is opened.
8. Your own other Macs also look offline to each other with sharing off.

## Connecting

### Inviting

```
Network
┌──────────────────────────────────────────────────────────┐
│ Invite people                                            │
│ They press your link and you're connected. You can then  │
│ use each other's Macs while they're idle.                │
│ They see you as Srujan Rao.  Change                      │
│ [ Copy invite link ]  [ New link… ]                      │
│ Copied. Anyone can use it · 7 days left                  │
│                                                          │
│ Link from 14:40                                          │
│ 2 joined · 7 days left                                   │
│ Rahul, Priya                            [Copy] [Cancel]  │
└──────────────────────────────────────────────────────────┘
```

- **Copy invite link** copies the newest link that still works. If there's none, it makes one for 7 days and no limit.
- **New link…** asks how long it works and for how many people, then makes and copies it. The others go on working. For "Never" with "No limit" it says: "Anyone who gets this link can connect with you
  until you cancel it."
- Each open link shows how many joined, who of them is still connected, and how long it works. The row goes when it's full, has run out or is cancelled.
- **Cancelling** a link disconnects nobody.
- When somebody has used it, macOS says "Rahul is connected", and they're on the page.
- Your name is in the link. Change it, and your open links have the new one; those you sent already go on working, and show the old one.

### Pressing the link, with PostLab

1. The page in the browser says "Srujan Rao invites you to connect", with **Open PostLab**.
2. PostLab asks: "Connect with Srujan Rao? You can then use each other's Macs while they're idle. You can disconnect at any time." **[Connect]**
3. You're on their **Network** page at once. If your Mac is on, they're connected within seconds. If not, you're **Offline** there, and it finishes by itself once both Macs are on.

### Pressing the link, without PostLab

1. The same page offers **Download for Mac**, which starts the download itself instead of leading to a list of files. The page keeps the invitation in that browser.
2. They install and open PostLab. It opens the page once more, which hands the invitation over. The browser may ask whether it may open PostLab.
3. The welcome page asks "Connect with Srujan Rao?" while the install goes on. They needn't wait for it to finish.

If that fails, for example in another browser, they press the link again.

### On a phone

The page can't install anything there. It says "Open this on your Mac", with **Send to my Mac** (the phone's own share sheet) and **Copy link**. Opening it on a phone doesn't use it up.

### When a link doesn't work

| What happened | What they see |
|---|---|
| As many as it's for have joined | "This invitation is full. Ask Srujan for a new one." |
| It has run out or was cancelled, or Srujan disconnected them | "This invitation has ended. Ask Srujan for a new one." |
| Connected already | "You're connected with Srujan already." |
| Your own link | "That's your own link. Send it to somebody else." |
| Part of it is missing | "This link isn't complete. Copy the whole link." |

Your Mac is what knows this, so they're told once both Macs are on. It then stands in your place on their **Network** page, with **Remove**.

### Your other Macs

**Add another Mac…** makes a link that works once, for 10 minutes. Open it on that Mac, press **Add this Mac**, and it's one of yours. Your main Mac says
"MacBook Air is now one of your Macs", with **Remove**. Everyone you're connected with then has it too, and your own Macs can use each other. The Mac you started on is your **main
Mac**: people are invited and Macs added or removed there. What a Mac was connected with by itself ends when it's added. It can also take itself out.

### Limits and ending it

- **Both Macs have to be on at the same time** for anything to get across. Until then the Mac that has something to say keeps it, for as long as it takes.
- Two people who invite each other are connected once. There's no limit to connections. What there is: macOS lets a program open about 10,000 files, and a Mac you're connected with takes two.
- **Disconnecting:** either side can, at any time, without the other's agreement. Your Macs refuse them at once, stop their run and delete its data. Their Macs do the same with yours as
  soon as they hear of it. If a run of yours is on one, PostLab says so before you disconnect.
- **Whoever you disconnect can't come back by a link that was open then.** One you make later lets them in. If the link they joined with is still open, the question offers to cancel it too: after
  installing PostLab afresh they'd be somebody new, and it would work for them.
- **Whoever leaves by themselves can come back** by the same link, and doesn't take a second place.

## The welcome page

```
Welcome to PostLab
Train models on your friends' idle Macs.

  Install Python 3.11                 Done
  Create the environment              Running
  Install PostLab and PyTorch         Waiting

  (newest output)

A one-time download of about 200 MB. PostLab then opens when you log in and keeps itself up to date.
```

- No questions and no **Get started**. When it's done, PostLab opens on **Start**, or on **Network** after an invitation.
- After an update the same page says "Setting up PostLab", as today.
- If a step fails: what went wrong, **Retry** and **Show full log**, as today.

## The Network page

Replaces Hosts. **Invite people**, then people, each with their Macs:

| Shown as | Means |
|---|---|
| Idle | Lending, and nothing is running on it. Runs go here |
| Training | Busy. With whose run only if it's yours |
| On battery | Lending, but waiting for power |
| Offline | Off, asleep, without internet, or its owner has sharing off. It doesn't say which. It stays on the page |

- **It's live.** What changes on their Mac shows here at once, with no button to refresh.
- Each Mac shows its chip and memory, and whether the connection is direct.
- **PostLab still picks the Mac.** This page is for seeing, not for choosing.
- With no connections, the page shows **Invite people** and your Macs. This Mac then lends to nobody.
- **Share this Mac** says "Your connections can use this Mac" instead of "anyone who uses PostLab", and names whose run is on it.

## Which Mac a run gets

The planner decides ([SPEC-planner](SPEC-planner.md)), and a run that has started can move ([SPEC-movable-runs](SPEC-movable-runs.md)). If a Mac refuses, the next one is tried. If none is left, the
page says why for each.

## Who sees what

| | Your connections | Their connections | iroh's public servers |
|---|---|---|---|
| Your name | Yes | No | No |
| Your Macs: chip, memory, whether they're idle | Yes, while sharing is on | No | No |
| Who else you're connected with | No | No | They could guess it from which Macs talk |
| Examples and models of a run | Only the owner of a Mac that works on it | Only as in "One run on many Macs" | No |

**What it doesn't protect from,** said on the page:
- **Whoever gets a link can connect,** also if it was forwarded or posted somewhere. You see who it was by a notification and on the page, and can disconnect them and cancel the link. A name can be
  made up. That's the price of having no second yes, and why a link ends after 7 days unless you choose otherwise. A link for another Mac of yours is worth more: whoever opens it is treated as you. So that one lasts
  10 minutes, and says so.
- **The owner of a Mac that works on your run could read your examples.** They're encrypted on the way, but a Mac has to open them to train. We make it hard:
  PostLab keeps examples in memory, and never writes them to a file or log there. We say "hard to read", never "can't be read".
- Connected Macs learn each other's internet address, and so could anybody who has a link of yours, also an old one.
- A connection still can't run code on your Mac, only PostLab's own training.

## One run on many Macs

Rahul and Priya are both connected with you, but not with each other. When a run of yours uses both their Macs, these have to talk directly.

- **Your PostLab tells each of them who the others are.** It's connected with both already, so it says so directly. There's nothing that could be forged, stolen or passed on, as with a signed pass.
- A Mac lets a stranger in only if the owner of the run that's on it right now, one of its own connections, named that Mac.
- **It allows handing over pieces of that run, and nothing else.** The engine refuses every other request.
- It ends with the run, or as soon as either of them disconnects from you.
- **Only by a direct way.** If two Macs can't reach each other without a relay in between, they don't train together: a run's pieces are gigabytes, and iroh's relays aren't there for that. Your PostLab says so and goes on without. The same if they lose their direct way in the middle of a run, though you still reach both: they look for one for 2½ minutes, then the run goes on without one of the two.
- A Mac never calls an address because a request says so, only a Mac by its ID.
- They see each other's Mac ID and internet address, not names. **Share this Mac** says this can happen.

Built with `shared-batches` and `split-model` (`net/ways.py`, `net/people.py`). One run on one Mac doesn't need it. **Changed 12-30:** the first plan was a signed pass, renewed every hour.

## How it's built

- **IDs:** a person's ID is a key pair, kept in the main Mac's Keychain. Each Mac has two lasting ones, for lending and for using others, since those are two
  programs. Today the second is new at every start (`net/dial.py`), so a host can't recognise it.
- **A card** says which Macs are a person's. It's signed with the person's key and numbered; the highest number counts. Every Mac on it has signed that it belongs
  there, so nobody can put somebody else's Mac on their card. Connections keep each other's card.
- **An invitation** is a random secret, kept by the Mac that made it, with its end, its number of places, who has joined and whom it refuses. The link holds the person's ID, the ID of the Mac to reach, the secret and the name, all after the `#`, which browsers don't send.
- **Pressing Connect** sends the same sealed, signed message as today's request. It holds the secret. If that matches an open invitation, your PostLab accepts at once and notes
  who it was.
- **Never more than it's for, also when two press at once:** only your Mac decides, one after the other. The same person asking again, because the answer got lost, gets the same answer.
- **Each Mac keeps its own list of connections.** There's no shared list, no owner, and nothing to agree on between more than two people.
  Your other Macs get theirs from your main Mac, by the same sealed messages: only what changed, or everything if one hasn't read the last. They never get your key.
- **`net/accept.py`** looks up the caller's ID, which iroh has checked, and closes the connection before the first request if it isn't on a card we hold.
- **The app reads the cards, the engine doesn't.** The app gives it a list, Mac ID to person ID (`PUT /v1/people`). Until then nobody is let in, and
  whoever is taken off it is cut off at once.
- **No keys between people.** The network side and the engine are one program, so it tells the engine who each connection belongs to (`net/people.py`). The engine's key
  is then only for programs on the same Mac. (In 0.5 everybody shares one key, and the engine can't tell people apart.)
- **Signing and sealing:** `ed25519-dalek` and `crypto_box`. An ID is enough to seal a message for its owner, so there's no second key to hand around.
- **Every session and saved state belongs to a person.** For anybody else it doesn't exist, also with the right ID.
- **How `pick.rs` picks a Mac doesn't change.** It goes by the live state; a Mac that got busy in between refuses, and the next one is asked.
- **Any number of open connections from Macs we know (`accept.py`)**. Only those that haven't shown yet which Mac they are count, up to 320, and then the oldest of them goes. Measured with 300: 50 MB more
  memory, 2% of one core. Each takes two open files, and macOS gives an app 256, so the engine and `link` ask for 10,240.

### From Mac to Mac

**Something that always listens.** Today only the engine does, and it stops with sharing off. So the small helper that already leads to others' Macs (`postlab.link`) listens as well, for as long as PostLab
is open. It doesn't load PyTorch. The engine keeps doing runs, and only those.

**Each pair of Macs keeps one connection open,** with both able to talk. Who's on it is what iroh has proven.

| What happens | What PostLab does |
|---|---|
| A Mac comes online or wakes | It contacts everybody it knows, all at once. Those who are off needn't be asked again: they'll do the same |
| Idle, training, on battery, sharing on or off | It tells everybody at once |
| Nothing | One of the two sends an empty packet every second, and the other's network answers it by itself. **After 3 seconds without one it's Offline** |
| It goes to sleep or quits | macOS says so before, so it says goodbye |
| It wakes | It contacts everybody anew |
| Another network | iroh moves the connections, and it contacts whoever wasn't there |
| It crashes, or the Wi-Fi is gone | The 3 seconds above |
| Anything that was missed | Every minute it tries again whoever it has no connection to |

- **The app knows the state, the helper only carries it.** What it says to each person can differ: only they hear that the run is theirs.
- **A run never ends because of this.** It has its own way of waiting and carrying on.
- **With sharing off** it says nothing about this Mac, and still hears others and takes messages.

**Messages** (somebody pressed your link, the answer, a new card, a goodbye, and those between your own Macs) go the same way, to the person's main Mac:
- They count as delivered once the app there **has saved them** and said so. Before, any of the person's Macs could take one that it can't read, and it was lost.
- They're signed and sealed as before, are kept until they're delivered, and go in order.

**Strangers** reach one thing: they can hand over one message of at most 4 KB, and only an open invitation makes it count. The secret is checked first. At most 5 at a time, each with 10 seconds, and
never in the place of somebody we know.

**What they say to each other** (`net/peers.py`), so that both sides can be built and tested apart:

| | |
|---|---|
| Two entrances, on the ID in `uses` | `postlab/people/1` for Macs we know, `postlab/invite/1` for strangers. The engine keeps its own, on `lends` |
| Between two we know | One stream, one JSON line each: `state` (everything the Network page shows of a Mac, or nothing with sharing off), `message` with a number, `took` with that number and `saved`, `ended`, `used` or `later`, `bye` |
| From a stranger | One `message`, one `took`, then it's closed |
| App to helper | `peers` (the Macs we know), `say` (the state for each), `send` (a message to one that's there), `ask` (one to a Mac that may not know us, for as long as it takes) and `stop`, `took` and `answer` (what became of theirs), `sleep`, `wake` |
| Helper to app | `listening`, `peer` (there or gone, direct or relay), `state`, `message`, `stranger`, `took`, `asleep` |

A line it doesn't know is passed over, so versions can differ. At most 8 KB each, and 5,500 characters for a sealed message.

**The page behind a link** is one plain file on GitHub Pages, and on PostLab's own site once there is one ([backlog](../docs/backlog.md)). It contacts nothing, and what's after the `#` never reaches the hosting. It's in `page/`.

**What's left of others' servers:** iroh's public ones help Macs find each other, and pass on encrypted data when two can't connect directly. Our own would be a setting (`--relay`), not a rebuild.

**Tried on 2026-12-29** over iroh's public network, 12 pretend Macs on one computer: seen 1.5 to 2.1 s after PostLab's network starts; a change in 2 ms plus the way there; gone 0.3 s after quitting, and
about 3 s after a crash or freeze (34 s without the "still here"). The same when only a relay connects them. In 10 minutes, two of four in the background and two real trainings beside them,
nobody ever looked offline.

**Tried on 2026-12-30** with the real app on a clean Mac in a virtual machine (`scripts/vm.sh`, `core/tests/vm_real.rs`), as another Mac saw it:

| On that Mac | Seen after |
|---|---|
| First start with an invitation, install done | Connected in 9 s, usable after 30 s: PyTorch loads for the first time |
| Its network goes, for 40 s | Offline after 2.7 s; back 0.7 s after the network |
| It's frozen for 20 s | Offline after 3.9 s; back 0.1 s after it goes on |
| PostLab quits, and is opened again | Offline after 0.5 s; back after 9 s |
| The whole Mac crashes, and is started again | Offline after 2.9 s; back 50 s after the start, by itself |

Not tried: real sleep, which a virtual Mac can't do, and two homes.

**What it costs,** one helper with that many Macs connected:

| Macs | Of one core | Memory |
|---|---|---|
| 1 | 0.05% | 46 MB |
| 50 | 0.5% | 25 MB |
| 300 | 3.8% | 66 MB |

So it's the same on battery. ("Still here" as a line of text each way took 5% with 50.)

**New dependencies:** Tauri's deep-link plugin, Apple's own framework for notifications (Tauri's plugin uses one that Apple gave up), and a small library for signing and sealing in the Rust core.

**Considered instead**

| Option | Why not |
|---|---|
| Groups with owners (the draft before this) | Lets in people you didn't choose; needs signed member lists, owners and one group at a time |
| One link that connects everybody who presses it with each other | You'd lend to people you didn't choose. It's a group again |
| A short link, like Discord's | It needs a server of ours to look it up |
| Taking the link from the clipboard after installing | macOS asks whether PostLab may, and it would look at what everybody last copied |
| Opening the browser at the first start only for people who were invited | Nothing tells PostLab who was |
| Using connections of connections | You'd lend to people you don't know |
| Bringing connections over from LinkedIn or X | LinkedIn only gives them to approved developers, X charges for each, and most aren't people you'd lend to |
| Our own small server for messages to Macs that are off (as first built) | Decided by the user. Two Macs that are never on together can't share compute either |
| The engine listens all the time | It would keep PyTorch in memory on Macs that share nothing |
| iroh inside the app itself, in Rust | Cleaner, but a second copy of what works in Python. Worth it if the helper ever goes |
| Passing news on through other people's Macs (gossip) | They'd learn who knows whom |

**Looked into on 2026-12-29:** macOS keeps no web address for downloads any more (none for 1,991 downloads on this Mac), so PostLab can't learn from it who came by an invitation.

## To try before building

Shown to work on 2026-12-28, on one computer: a host sees who's calling and turns a stranger away; a signed list that was changed is noticed. And on 2026-12-29: a card
signed in Rust checks out in Python under the same ID that iroh reports, and can be sealed with that ID alone; the engine is told who each connection
belongs to, with 8 people at once and none mixed up.

Not tried: the same between two real homes. Only at the end, with the friend's Mac.

## What goes

- **All of 0.5's ways:** the old list, pairing codes, **Add host**, and everything that carried settings or hosts over. Nobody uses it.
- **`service/`**, its address in the build, and what the app had for it. It was never deployed.
- The old list in Cloudflare (`postlab-list`) is deleted, with the user's yes at that moment.

## Commands

```
(cd python && uv run --all-extras pytest tests/net tests/engine -q)
cargo test --manifest-path desktop/Cargo.toml --workspace
(cd desktop && npm test)
(cd page && npm test)
```

## Project structure

```
desktop/crates/core/src/connections.rs   requests, cards, my connections; replaces group.rs and pairing.rs
desktop/crates/core/src/hosts.rs         each connection's Macs and their state
desktop/crates/core/src/link.rs          the helper: who's there, their state, messages
desktop/ui/src/pages/Network.tsx         invite, people and their Macs
python/src/postlab/net/peers.py          one connection for each Mac: state, "still here", messages, strangers
python/src/postlab/net/accept.py         who may in, and who they are
python/src/postlab/engine/app.py         sessions that belong to a person
page/index.html                          the page behind a link
```

## Testing

- **Isolation, with real engines and iroh:** you, Rahul and Priya, where only you know both. No request from Rahul reaches Priya's engine or the other way round, also with a
  known Mac ID, an old key, or a session ID of yours.
- **Invitations:** used twice, by two at once, with either Mac off when it's pressed, by 60 people, one more than it's for, after it has run out, ten years later if it never does, cancelled, damaged, your own, from somebody you're connected with, both inviting each other. By somebody you disconnected, and by somebody who left.
- **Strangers:** without an invitation, with a full one, too much, too slowly, 100 at once, and asking for anything else. Nobody is ever connected without a link you made and a Connect they pressed.
- **Who's online,** with real iroh: starts, quits, is killed, is frozen for 10 and for 60 seconds, loses its network, both contact each other at once, the helper dies. During a training step that keeps the Mac busy,
  nobody may look offline.
- **Messages:** the main Mac off and another on, the app gone before it saved, sent twice, months later, in the wrong order.
- **The page:** with PostLab, without it, on a phone, at the first start with and without an invitation. It still contacts nothing.
- **First start:** from an empty Mac to **Start** without a press; with an invitation, connected before the install is done.
- **Disconnecting:** during a step, with the other Mac off, and both at once. Afterwards nothing gets through and no data is left.
- **Cards:** forged, older than the one we have, or with somebody else's Mac on it.
- **Privacy:** a run with a marked example; afterwards the mark is in no file or log of PostLab's on the host.
- **Passes** (with the module that builds them): run out, for another run, from someone who isn't a connection, used to ask the engine for something else.
- **Many:** 50 connections with 2 Macs each, 20 of them coming and going, simulated on one computer.

## Success criteria

1. **With PostLab on both Macs:** from pressing the link to connected in at most 2 presses in the page and PostLab, plus the browser's own question. Nothing is typed. Connected
   within 5 seconds of pressing **Connect** when both Macs are on, on different networks.
2. A week later a run starts on a connection's idle Mac, and nobody has done anything in between.
3. Someone who isn't a connection gets no answer from the engine, whatever they know.
4. After disconnecting, your own Macs that are on refuse that person within 5 seconds.
5. A Mac added to a person shows up for all their connections that are on within 5 seconds, without anybody doing anything.
6. **Who's online, between two homes:** a Mac that comes online or wakes shows within 5 seconds of having internet, a change within 1, quitting or sleeping within 2, a crash or lost Wi-Fi within 5.
   No request goes to a server of ours, because there is none.
7. On the Network page, nobody can see who else a person is connected with, or whose run keeps a Mac busy.
8. **Without PostLab:** after installing, nobody has to look for the link again, if they use the same browser.
9. A link connects no more people than it's for, and the next one is told once both Macs are on.
10. No page shows a code or a number to compare, or a field to paste one into. A new install gets to **Start** without a question.

## Boundaries

- **Always:** check who's calling before the engine; one **Connect** press before anybody is connected; tell the inviter who it was; show whose run is on your Mac.
- **Ask first:** putting the page online; deleting the old list in Cloudflare.
- **Never:** connect anybody without an open invitation; use the Mac of a connection's connection, except for pieces of a run it was told about; write names, links or cards to a log; read the clipboard.

**Known weaknesses**
- **Losing the main Mac** means a new ID, and connecting with everyone again.
- **You disconnect somebody while another Mac of yours is off.** Their PostLab drops all your Macs as soon as it hears of it, and yours that was off hears of it once it's on together with your main Mac.
  Before that it would still let them in, so only somebody who has changed their PostLab, or hasn't heard yet, could use it for that long.
- **Two people who are never on at the same time** never get connected. They couldn't use each other's Macs either.

## Out of scope (deferred)

| Idea | When |
|---|---|
| A Share button with WhatsApp, Messages and AirDrop beside **Copy invite link** | After this works; copying is enough to try it |
| Signing in with X or LinkedIn, as a "verified" badge | When names people can't check become a problem |
| Stars and standing: who lends more goes first | Module `standing`, once people wait for Macs. Knowing whose run it is, built here, is what it needs |
| Lending to some connections and not others | When somebody asks |
| Moving the main Mac's ID to a new Mac | Before we open to many people |
| Stopping other programs on a host from looking into PostLab's memory | Looked into before `split-model` |
| Profiles, a feed, search, suggested people, "6 connections" | Not planned: they need a service that knows who knows whom |

## Open questions

None that block the plan.
