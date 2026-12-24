# 0.5 two-Mac test

SPEC-group's, SPEC-auto-update's and SPEC-network's success criteria on two real Macs **on different networks**, from
the notarized `.dmg`, with no terminal on either Mac. **Host** = the friend's Mac. **Renter** = your Mac.
It also closes what V1 ([v1-results.md](v1-results.md)) and 0.4 ([two-mac-0.4.md](two-mac-0.4.md)) left open.

**Short of time?** Do steps 1 and 2, then the three under [Retest](#retest-what-041-left-open).

## Build

| | |
|---|---|
| File | `dist/PostLab-0.5.0.dmg` |
| SHA-256 | `a601767ad8b660e334e404dcd3d943815510cb2de65d9e9e546c34513843450a` |
| Commit | `a49cee2` |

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
4. **Network drop:** around step 20, turn the renter's Wi-Fi off for 30 seconds, then on. Within about 15 seconds the
   job says **Waiting** and "Can't reach …"; then the curve carries on by itself, without an error.
5. After step 50 it says **Downloading the adapter: … of 70 MB**. Direct: seconds. Through a relay: about 20 minutes.
   Note how long it took, the first → final loss, and the time per step.
   The host's Share page now says **Done: waiting for your friend to finish**.
6. **Try it** → "Where is the treasure buried?" and one question of your own. Pirate talk only under **Fine-tuned**.
7. **Finish and free the host…** → **Finish**. The host goes back to "Ready for a job".
8. **7B:** choose **Qwen 2.5 · 7B**, Quick, **Train**, on the 16 GB Mac. This also closes the PyTorch engine's test.

**The host changes**

9. **Changing networks:** switch the host to another network. On the renter's Mac it's **Available** again within a
   minute.
10. **Unplug:** step 1 of the Retest below.
11. **New key…** (Share, Advanced). Nobody does anything; the next job works.
12. Turn **Share this Mac** off: the host is gone from the renter's Hosts within half a minute. Turn it on again.
13. Close the host's lid for 4 minutes: it's gone too.

**By itself**

14. **Host:** log out and in. PostLab is in the menu bar, no window opened, and sharing is on.
15. **Once 0.5.1 is out and the repository is public:** leave both Macs alone with the window closed. Within 75
    minutes both run 0.5.1 (**PostLab → About PostLab**), sharing is on, and macOS asked for nothing.

## Retest: what 0.4.1 left open

About 15 minutes. Nobody copies a code: the Macs have found each other in step 2.

1. **A real unplug, on different networks.** Renter: **Quick** (50 steps) → **Train**. At step 15 or so the host pulls
   the cord. One step later the renter's job says **Waiting** and which step it carries on from (the last
   ten), and the host says "Paused: on battery". After a minute, plug in: within about 15 seconds the job carries on from that step by itself.
   Then the download, **Try it**, **Finish**. Leave **Only on power adapter** on, on the host.
2. **The host's Wi-Fi off for 30 seconds,** with no job running. Within seconds the host's Share page says "Connecting…",
   and 15 seconds later "No internet connection". On the renter's Mac, with **Advanced → Hosts** open, it's **Offline** within about 15
   seconds. On again: "Reachable from anywhere", and **Available** within about 10 seconds more, without anyone
   touching the renter's Mac. It stays on the list all the time: that forgets a Mac only after 3 minutes.
3. **Speed, both on one Wi-Fi.** The host says **Direct**. **Quick** once more, touching nothing. Note the time under
   **Done**. 0.2.1 took 46 to 86 s for 50 steps on 2026-12-24, and 71 s on 2026-12-22. 0.5 trains with PyTorch
   instead of MLX, which took 1.5 to 1.9 times as long per step here on the M2, so up to about twice those times is
   expected.
   From the renter's Terminal, `nc -z <host's address> 8790` fails: the port isn't open to the network.

## Results

| | Result |
|---|---|
| Found each other within a minute, nothing sent | |
| Whole flow on different networks; direct or relay? | |
| A 30 s drop mid-job: says Waiting, then carries on | |
| 7B on 16 GB | |
| Host changes network | |
| Retest 1: a real unplug, different networks: waits, carries on from which step? | |
| Retest 2: host's Wi-Fi off 30 s: what each Mac said, and after how long | |
| Retest 3: 50 steps on one Wi-Fi: seconds | |
| The host says "Done: waiting for your friend to finish" | |
| New key: nobody does anything | |
| Sharing off, and lid closed: it goes | |
| After login: menu bar only, sharing on | |
| 0.5.1 arrives by itself, no Keychain or Gatekeeper prompt | |
| No PostLab port open to the network | |
| Local network question? | |

The runs with 0.4 are in [two-mac-0.4.md](two-mac-0.4.md).
