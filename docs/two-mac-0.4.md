# 0.4 two-Mac test (D14)

SPEC-network's and SPEC-desktop's success criteria on two real Macs **on different networks**, from the notarized
`.dmg`, with no terminal on either Mac. **Host** = the friend's Mac. **Renter** = your Mac.
It also closes what V1's run 2 left open ([v1-results.md](v1-results.md)).

## Build

| | |
|---|---|
| File | `dist/PostLab-0.4.0.dmg` |
| SHA-256 | `c6b0f46cba246df66ef53e90680915b967064af5480822797341135b2bce7e0e` |
| Commit | `aeef64c` |

## Before you start

1. **Both Macs:** macOS 15 or later. Finish any 0.2 job in 0.2.1 first: 0.4 can't reach it.
2. **Both Macs:** download the `.dmg` through a browser or AirDrop (not from a WhatsApp chat: macOS
   refuses to run apps from there), open it, and drag PostLab to Applications, replacing the old one.
3. **Networks:** put them on different ones, for example the host on home Wi-Fi and the renter on a
   phone's hotspot. Nothing to install or sign in to. If Tailscale is there from before, quit it.
4. **Host:** plugged in, lid open.

macOS may ask whether PostLab can find devices on the local network. Either answer should work; note
which you gave.

## Steps

**Host (friend):**
1. Open PostLab → **Share this Mac** → turn it on. Under **Connect a friend** it says **Reachable from
   anywhere** within about 10 seconds.
2. **Copy pairing code** and send it privately: it contains the key.

**Renter (you):**
3. **Hosts** → **Add host…** → paste the code → **Add**. The host shows **Available**, named after its chip
   and memory. Switch to **Advanced**: **note whether it says Direct or Through a relay.**
4. **Fine-tune** → **Use sample** → **Quick** (50 steps) → **Train**.
5. **Network drop:** around step 20, turn the renter's Wi-Fi off for 30 seconds, then on. The curve
   pauses, then carries on without an error.
6. After step 50 the job says **Downloading the adapter: … of 70 MB**. Direct: seconds. Through a relay:
   about 20 minutes. Note how long it took.
7. When it's **Done**: note the first → final loss, and the time per step.
8. **Try it** → "Where is the treasure buried?" and one question of your own. Pirate talk should
   appear only under **Fine-tuned**.
9. **Finish and free the host…** → **Finish**. The host goes back to "Ready for a job".

**Host (friend):**
10. **Changing networks:** switch the host to another network (a hotspot). The page says "Connecting…",
    then "Reachable from anywhere". On the renter's Mac the host is **Available** again within a minute,
    with the same code.
11. **Unplug check:** the renter starts another job. Once it's training, pull the power cord. One step
    later the renter's job ends with "The host Mac was unplugged." Plug in → "Ready for a job".
12. **New key…**. On the renter's Mac the host says "Key not accepted: pair again".

**Both on one Wi-Fi** (if you can): the host says **Direct**, and 50 steps take at most 10% longer than
0.2.1's 71 s (V1 run 1). From the renter's Terminal, `nc -z <host's address> 8790` fails: the port isn't
open to the network.

## Results

| Criterion (SPEC-network) | Result |
|---|---|
| 1 Different networks, whole flow | |
| 2 Host changes network, same code works | |
| 3 A 30 s drop mid-job | |
| 4 Same Wi-Fi: at most 10% slower than 0.2.1 | |
| 5 No PostLab port open to the network | |
| 6 No "Tailscale", "LAN" or `--bind-lan` left | ✅ 2026-12-22, `grep` over app, python and scripts |
| Direct or relay? Local network answer? | |
| V1's open checks: Finish, unplug, opening the `.dmg` | |

### First run, 2026-12-23 (a check build of 0.4 on the renter's Mac)

Read from the job's own files afterwards; nobody noted the networks or whether it said Direct, so it closes
none of the rows above. Host: a friend's Mac, Apple M1 Pro, 16 GB.

- Pairing and a Standard job, 100 steps: loss 4.62 → 0.17 in 78 s, no errors, 10 checkpoints.
- The adapter (65 MB) arrived within 6 s of the last step, and Try it was opened.
- **Finish** wasn't pressed. Not tried either: a network drop, changing networks, unplugging, a new key.
