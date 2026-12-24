# 0.5 two-Mac test

SPEC-group's, SPEC-auto-update's and SPEC-network's success criteria on two real Macs **on different networks**, from
the notarized `.dmg`, with no terminal on either Mac. **Host** = the friend's Mac. **Renter** = your Mac.
It also closes what V1's run 2 left open ([v1-results.md](v1-results.md)).

## Build

| | |
|---|---|
| File | `dist/PostLab-0.5.0.dmg` |
| SHA-256 | |
| Commit | |

## Before you start

1. **Both Macs:** macOS 15 or later. Finish any 0.2 job in 0.2.1 first: newer versions can't reach it.
2. **Both Macs:** download the `.dmg` through a browser or AirDrop (not from a WhatsApp chat: macOS refuses to run
   apps from there), open it, and drag PostLab to Applications, replacing the old one. **This is the last time.**
3. **Networks:** put them on different ones, for example the host on home Wi-Fi and the renter on a phone's hotspot.
4. **Host:** plugged in, lid open.

macOS may ask whether PostLab can find devices on the local network. Either answer should work; note which you gave.

## Steps

**Finding each other**
1. **Both:** open PostLab. On a new Mac, press **Get started** and leave **Share this Mac** on. On a Mac that had
   PostLab before, turn it on once under **Share**. Share says **Reachable from anywhere** within about 10 seconds.
2. **Renter:** **Fine-tune**. Within a minute **Train on** says "Any free Mac: right now that's Apple M1 Pro, 16 GB".
   Nobody sent anything. In **Advanced → Hosts**: **note whether it says Direct or Through a relay.**

**A job**

3. **Renter:** **Use sample** → **Quick** (50 steps) → **Train**.
4. **Network drop:** around step 20, turn the renter's Wi-Fi off for 30 seconds, then on. The curve pauses, then
   carries on without an error.
5. After step 50 it says **Downloading the adapter: … of 70 MB**. Direct: seconds. Through a relay: about 20 minutes.
   Note how long it took, the first → final loss, and the time per step.
6. **Try it** → "Where is the treasure buried?" and one question of your own. Pirate talk only under **Fine-tuned**.
7. **Finish and free the host…** → **Finish**. The host goes back to "Ready for a job".
8. **7B:** choose **Qwen 2.5 · 7B**, Quick, **Train**, on the 16 GB Mac. This also closes the PyTorch engine's test.

**The host changes**

9. **Changing networks:** switch the host to another network. On the renter's Mac it's **Available** again within a
   minute.
10. **Unplug:** the renter starts another job. Once it's training, pull the power cord. One step later the job ends
    with "The host Mac was unplugged." Plug in → "Ready for a job".
11. **New key…** (Share, Advanced). Nobody does anything; the next job works.
12. Turn **Share this Mac** off: the host is gone from the renter's Hosts within half a minute. Turn it on again.
13. Close the host's lid for 4 minutes: it's gone too.

**By itself**

14. **Host:** log out and in. PostLab is in the menu bar, no window opened, and sharing is on.
15. **Once 0.5.1 is out and the repository is public:** leave both Macs alone with the window closed. Within 75
    minutes both run 0.5.1 (**PostLab → About PostLab**), sharing is on, and macOS asked for nothing.

**Both on one Wi-Fi** (if you can): the host says **Direct**. From the renter's Terminal, `nc -z <host's address> 8790`
fails: the port isn't open to the network.

## Results

| | Result |
|---|---|
| Found each other within a minute, nothing sent | |
| Whole flow on different networks; direct or relay? | |
| A 30 s drop mid-job | |
| 7B on 16 GB | |
| Host changes network | |
| Unplug | |
| New key: nobody does anything | |
| Sharing off, and lid closed: it goes | |
| After login: menu bar only, sharing on | |
| 0.5.1 arrives by itself, no Keychain or Gatekeeper prompt | |
| No PostLab port open to the network | |
| Local network question? | |

### With 0.4, 2026-12-23 (a check build of 0.4 on the renter's Mac)

Read from the job's own files afterwards; nobody noted the networks or whether it said Direct, so it closes
none of the rows above. Host: a friend's Mac, Apple M1 Pro, 16 GB.

- Pairing and a Standard job, 100 steps: loss 4.62 → 0.17 in 78 s, no errors, 10 checkpoints.
- The adapter (65 MB) arrived within 6 s of the last step, and Try it was opened.
- **Finish** wasn't pressed. Not tried either: a network drop, changing networks, unplugging, a new key.
