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
| 1 Different networks, whole flow | **Open.** Trained across networks twice, but no single job did download, Try it and Finish that way |
| 2 Host changes network, same code works | ✅ the code; ⚠️ slow: about 2 minutes, and the host still said "Reachable from anywhere" with no network |
| 3 A 30 s drop mid-job | ✅ for two 10 s drops, one ending on another network (training paused 14 s and 21 s). 30 s not run |
| 4 Same Wi-Fi: at most 10% slower than 0.2.1 | **Open.** No clean run; the hint we have is slower (below) |
| 5 No PostLab port open to the network | ✅ on the host (`lsof`: none listening). `nc` from the renter not run |
| 6 No "Tailscale", "LAN" or `--bind-lan` left | ✅ 2026-12-22, `grep` over app, python and scripts |
| Direct or relay? Local network answer? | Direct both times: 74 ms on one Wi-Fi, 103 ms with the host on a hotspot. No prompt on the host; the renter's answer not noted |
| V1's open checks: Finish, unplug, opening the `.dmg` | Finish ✅, unplug ✅, `.dmg` on the host ✅ (Safari), on the renter not noted |

### First run, 2026-12-23 (a check build of 0.4 on the renter's Mac)

Read from the job's own files afterwards; nobody noted the networks or whether it said Direct, so it closes
none of the rows above. Host: a friend's Mac, Apple M1 Pro, 16 GB.

- Pairing and a Standard job, 100 steps: loss 4.62 → 0.17 in 78 s, no errors, 10 checkpoints.
- The adapter (65 MB) arrived within 6 s of the last step, and Try it was opened.
- **Finish** wasn't pressed. Not tried either: a network drop, changing networks, unplugging, a new key.

### Second run, 2026-12-24: the release build on both Macs

Sources: the host's report, its 5-second log and 35 screenshots, and the jobs' own files on the renter's Mac.
Host: MacBook Pro, M1 Pro, 16 GB, macOS 26.7.3. Its download has the SHA-256 above.

| Step | Result |
|---|---|
| 1–3 Share, code, Add host | ✅ Reachable in about 10 s; Available; Direct |
| 4 Train (job `j_20261224-150042_46eb`, Standard: 100 steps) | ✅ loss 4.62 → 0.17 in 164 s, drops included |
| 5 Network drop | ✅ twice, about 10 s each: 14.0 s before step 23, 20.6 s before step 36, no error |
| 6 Download | ✅ 65 MB in at most 15 s (last step 15:03:30, file complete 15:03:45). The app doesn't show it |
| 7–8 Done, Try it | ✅ the job's own comparison talks pirate only under Fine-tuned. The treasure answer wasn't noted |
| 9 Finish | ✅ 2.0 GB → 0 on the host at 15:05:49, "Ready for a job" |
| 10 Host changes network | ⚠️ see criterion 2 |
| 11 Unplug (job `j_20261224-151055_e2dd`, on different networks) | ✅ ended at step 24, "The host Mac was unplugged."; host Paused, then ready again seconds after plugging in |
| 12 New key | ✅ "Key not accepted: pair again" |

**Speed, criterion 4.** Not a clean comparison: job 1 changed networks on the way. Its last 20 steps, on one Wi-Fi,
took 22.0 s; the same steps on 0.2.1 that afternoon took 17.3 s. The first 0.4 run on 2026-12-23 was faster than
0.2.1 (100 steps in 78 s against 110 s), on networks nobody noted. It needs one run with no drops.

**To fix, found here** (all fixed in 0.4.1, below)

1. The host says "Reachable from anywhere" with no network (57 s without an address). The cause isn't confirmed:
   the page only repeats what iroh says about its relay connection.
2. The renter takes a minute or more to see a host leave, and about as long to see it return.
3. An unplugged job loses its 24 steps, and its page offers only **New fine-tune**, even once the host is back.
4. For 24 hours, a done 0.2 job says "Its data is still on 192.168.…. Open it to finish.", but 0.4 can't reach it.
5. The host showed Available with no Connection or Round trip. (Not after pairing again, as first thought: right
   after New key the connection was gone, and the status was up to 15 s old.)
6. Smaller: show how long the download took; "Waiting for you to finish" instead of "Busy with a job" after Done.

### 0.4.1: what changed

| Finding | Fix | Checked |
|---|---|---|
| 1 "Reachable" with no network | The host looks for a route itself | Test with a pretend outage. **Not yet with real Wi-Fi off** |
| 2, 5 Old status | Asks again at once when a connection drops, every 5 s instead of 15, gives up after 10 s instead of 15 | Over the public relay with the host frozen for 57 s: gone within 15 s, back within 5 s |
| 3 Unplugged job lost | It waits, and carries on from its last save | The 0.5B model over iroh: the same final loss as without a stop, and nothing left on the host. **Not yet with a real cord** |
| 4 0.2 jobs | No more "Open it to finish" | Test |
| 6 Smaller | Download time under Details; "Waiting for you to finish" | Tests |

**Both Macs need 0.4.1** for the waiting: a 0.4.0 host doesn't take a job back, and says so.

**Build:** `dist/PostLab-0.4.1.dmg`, notarized, from `1b12ea7`. SHA-256
`6e88d747aced24a80fa4b51d6d05e6155fdbbde7ec07f7075d7a69c96b98665d`.

**Short retest, about 15 minutes, on different networks:**
1. Quick (50 steps) → at step 15 or so, the host pulls the cord. The renter says **Waiting**. After a minute, plug in:
   it carries on from step 10. Then Download, **Try it**, **Finish**. (Closes criterion 1.)
2. Host: Wi-Fi off for 30 seconds. Within seconds it says "Connecting…", then "No internet connection". On again:
   "Reachable from anywhere", and the renter shows it Available within about 10 seconds more.
3. Both on one Wi-Fi: Quick once more, touching nothing. Note the time under **Done**. (Closes criterion 4: 0.2.1 took
   46 to 86 s for 50 steps on 2026-12-24, 71 s on 2026-12-22.)
