# Spec delta: Macs that find each other (0.5)

Status: **replaced** in 0.6 by [SPEC-connections](SPEC-connections.md): no list, no service, and only people you're connected with. Still true is **Sending the job**, except that
PostLab needn't ask the Macs: each says how it's doing the moment that changes. The rest is kept as the record of 0.5, approved 2026-12-24. Module id:
`group`. Changes [SPEC-network](SPEC-network.md) (pairing) and the Hosts, New fine-tune and Share this Mac pages of
[SPEC-app-window](SPEC-app-window.md).

## Objective

You press **Train**, and PostLab sends the job to a Mac that's online and free. Connecting happens in the
background: nobody sends, pastes, opens or approves anything.

## Current behavior

Each host's owner copies a pairing code and sends it to each renter, who pastes it. iroh connects the Macs, but it
can't say which Macs exist: it needs an ID to dial, and its Python package has nothing for finding others.

## New behavior

### Connecting

PostLab connects to the list of Macs by itself whenever it runs. There's no account, link, code or question.

**Lending this Mac** is shown on the first-launch page as a switch that's already on, so there's nothing to press
and nothing hidden. It's remembered from then on (SPEC-auto-update). A Mac that had PostLab before 0.5 keeps the
choice it had: its owner turns sharing on once.

### The list of Macs

```
friend's Mac ── "I'm here", every minute while shared ──▶ the list ◀── "who's here?" ── your Mac
your Mac ═════════════════ the job, over iroh as today ═════════════════▶ friend's Mac
```

- A small service on Cloudflare keeps the list. **Jobs, examples and models never pass through it.**
- An entry holds the endpoint ID, pairing key and PostLab version. No name of the Mac or its owner: Macs are
  shown by chip and memory, as today, and can be renamed on your side.
- An entry goes when sharing is turned off or PostLab quits, and after 3 minutes without a sign of life.
- Pairing still happens underneath: PostLab adds each listed Mac to Hosts by itself, with its key in the
  Keychain, and follows **New key…**. The engine still checks the key on every request.
- If the list can't be reached, Macs you already know keep working, since iroh doesn't need it.
- A Mac that leaves the list leaves Hosts, unless one of your jobs is still there. Its name and key are kept for 30
  days, so it comes back as it was. One paired by hand always stays.

### Sending the job

**Train on** says "Any free Mac", and which one that is now. When you press Train:

1. PostLab knows from the Macs themselves, asked at most 5 seconds ago, which can take the job: shared, not
   busy, not paused for battery, the same PostLab version, and room for the model.
2. Of those it takes the one with the most memory for jobs. Your own Mac is never chosen.
3. If that Mac refuses before the first step (someone else was quicker, say), all are asked again and the next one
   is tried. It stays the same job, with the same page, which says who refused.
4. If none is left, it says why for each: "Apple M1 Pro, 16 GB: busy with a job". There's no queue.

A job that fails **after** the first step isn't moved to another Mac, and neither is one whose Mac was picked by hand.

### What changes on the pages

- **Hosts** lists the online Macs with their state. **Add host…** moves to Advanced. **Remove…** is only there for
  Macs paired by hand: a listed one would come right back.
- **New fine-tune:** picking a Mac by hand moves to Advanced.
- **Share this Mac:** **Connect a friend** becomes one line: whether others can reach this Mac. The pairing code
  moves to Advanced, for the SDK.

### Who can use your Mac

**Anyone whose PostLab is on the list.** With nothing to join, the app is the only ticket.

- While the repository is private, only friends have the app.
- Once it's public, anyone can install it. So the service has one setting, **new Macs: open or closed**. Closed,
  Macs it already knows carry on without noticing, and unknown ones are told PostLab isn't open to new Macs yet.
- **It's closed on the day the repository goes public,** and opened when the user says so.
- What a job can do doesn't change: train a listed kind of model on text, within the memory limit. It can't run code.
- The page says it plainly, in both directions: others can use this Mac while it's shared, and the owner of the Mac
  that trains could read your examples.

## How it's built

- **`service/`**: one Cloudflare Worker with one SQLite Durable Object. `PUT`, `DELETE` and `GET /v1/macs`.
- **Each Mac makes a random token**, kept in the Keychain. The first request ties it to that Mac's ID (the service
  stores only a hash), so nobody can change or remove another Mac's entry. Known Macs are recognised by it too.
- Entries up to 1 KB, at most 200 Macs, checked field by field.
- **Rust core:** `group.rs` (announce, list) and `pick.rs` (which Mac), over the existing `Hosts` and `Links`.
- **Its address** is built into the app: `desktop/list.url`, written once the service is deployed. A build without
  one (dev mode, check builds) finds nobody by itself and shows pairing by hand everywhere.
- **`net/accept.py`:** the limit of 8 connections becomes 32, so the Macs don't push each other out.
- **New dependency:** TLS for `ureq`: `rustls` with `ring` and the system's certificates, as the updater has it.
- **Known weakness:** the service believes the first Mac that claims an endpoint ID. Someone who knows an ID that was
  never on the list could claim it, and its owner's Mac then can't be listed. They can't take its place: iroh checks
  who answers. Checking a signature would close this, before the list is opened to strangers.
- **Made for a group:** every PostLab keeps a connection to every listed Mac and asks each one every 5 seconds while
  its window shows them (and the list every 15). Fine for a few dozen; to be changed before the list is opened to everyone.

**Cost:** free. Ten Macs shared all day send about 14,400 requests; Cloudflare's free plan allows 100,000 a day.

**Considered instead**

| Option | Why not |
|---|---|
| An invite link | Rejected by the user: it's still something to pass around |
| A secret built into the app | Public with the repository, so it protects nothing |
| Finding Macs on the same Wi-Fi | Friends are on different networks |
| No service: the Macs tell each other | Needs a Mac that's always on, or parts iroh's Python package lacks |

## Testing

- **Core:** picking (each reason a Mac can't take a job, none left, own Mac, refusal then the next one); a fake list
  with a Mac that vanishes, changes its key, or sends nonsense.
- **Service:** wrong token, bad fields, too many, expiry, closed to new Macs; run locally.
- **Together:** four PostLabs, two real engines, iroh and a local service on this Mac (`tests/group_real.rs`).
- **By hand:** the user and two friends, on different networks.

## Success criteria

1. Two fresh installs see each other within a minute of setup finishing, with nothing sent between the people.
2. **Use sample → Train** runs on the friend's Mac. No Mac was picked.
3. Two people press Train at once with two free Macs: both jobs run, on different Macs.
4. A Mac that's turned off disappears within 3 minutes, and jobs don't go to it before that either.
5. **New key…** on a host needs nothing from anyone.
6. With the service down, a job to a known Mac still works.
7. Closed to new Macs: known ones work as before, and a new install appears on no list and sees none.

## Boundaries

- **Always:** check the pairing key on every request; show when this Mac is lent, and to whom.
- **Ask first:** deploying the service or changing where it runs; opening it to new Macs once the app is public.
- **Never:** send the Mac's name, or anything about a job, to the service; log a pairing key.
- This replaces SPEC-network's "never put the pairing key in lookup records" for this list only. Nothing changes for
  iroh's own lookup.

## Out of scope

Nearest or fastest Mac, "idle" as in nobody typing, queues, moving running jobs, accounts, `ServiceClient()`
without a code.
