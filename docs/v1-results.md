# V1 two-Mac test (T24)

The V1 gate: SPEC-app-rent success criteria 1–3 on two real Macs, from the notarized
`.dmg`, with no terminal on either Mac. **Host** = the friend's Mac (rents out its time);
**Renter** = your Mac (sends the job).

## Build

| | |
|---|---|
| File | `dist/PostLab-0.2.1.dmg` |
| SHA-256 | `e95012f213211e8fda64da1e028444d37fadd2560089b486b5199fd176d0b66d` |
| Commit | `2422d31` (2026-12-22: 0.2.0 plus the review fixes, T26) |
| Notarization | app `a984d563-db18-4e02-af0b-58d739793dd7`, `.dmg` `1eb45c3a-5281-41cc-a2e8-65f6559317d4`: both Accepted and stapled |
| Checks | `spctl`: Notarized Developer ID (the `.dmg`, the app, and a quarantined copy); `stapler validate` passes for both; `syspolicy_check distribution`: "App passed all pre-distribution checks" |

Run 1 used `PostLab-0.1.0.dmg` from `a8841b9` (SHA-256 `7cb42ef83a37fa07b68133e4aae10d6d230b757fe25f740c5eaa79595298edad`).
Run 2 needs 0.2.1 on both Macs (0.2.0, from `11d3c1c`, works with it but has the bugs in T26).

Check the download on each Mac: `shasum -a 256 PostLab-0.2.1.dmg` should print the SHA-256
above. (Optional: it's the one terminal command, and it isn't part of the test.)

A Mac that ran an earlier PostLab build sets up its Python runtime again on first launch:
the runtime is tied to the wheel's SHA-256, and this wheel is new.

## Before you start

1. **Both Macs:** download the `.dmg` through a browser or AirDrop, open it and drag PostLab to
   Applications, replacing the old one. **Not from a WhatsApp chat:** macOS refuses to run apps
   from a `.dmg` opened there (see Run 1).
2. **Networking**, one of:
   - **Tailscale (recommended):** installed on both Macs, signed in to the same tailnet.
   - **Same Wi-Fi**, on a network you trust: the key travels unencrypted.
3. **Host:** plugged in, lid open.

## Steps (0.2.1)

**Host (friend):**
1. Open PostLab. Let setup finish if it runs. A Mac that used Host mode opens on **Share this Mac**;
   otherwise click it in the sidebar.
2. Turn the switch on. Under **Connect a friend**, pick Tailscale or **This Wi-Fi network**, then
   **Copy pairing code** and send it privately: it contains the key. Leave **Only on power adapter**
   on.

**Renter (you):**
3. **Hosts** → **Add host…** → **Paste** → **Add**. The host shows **Available**.
4. **New fine-tune:** the host is already chosen. Keep the 0.5B model, click **Use sample** ("118
   examples · 7k tokens · 0 truncated"), set **Steps** to 50 → **Train**.
5. The chart updates. The host's Share page shows the same step under **Current job**, and
   "Training" beside its menu bar icon.
6. **Network drop:** around step 20, turn Wi-Fi off on the renter's Mac for 30 seconds, then on. The
   chart pauses, then carries on without an error.
7. When it's **Done**: note the first → final loss, then **Save adapter…** to the Desktop.
8. **Try it…** → ask "Where is the treasure buried?" and one question of your own. Pirate talk
   should appear only under **Fine-tuned**. Click **Done**.
9. **Finish and free the host…** → **Finish**. The host's page goes back to "Ready for a job".

**Host (friend):**
10. Finder → Go → Go to Folder… → `~/Library/Application Support/PostLab/host/sessions/`. It should
    be empty, apart from anything left by an earlier job.
11. **Unplug check:** the renter starts another job. Once it's training, pull the power cord. One
    step later the renter's job ends with "The host Mac was unplugged.", and the host shows
    **Paused** in the menu bar and "Paused: on battery" on the page. Plug in → "Ready for a job".
12. Afterwards: **New key…**, so the code that was sent stops working.

## Results

### Run 1, 2026-12-22: the job works end to end; four checks still open

Renter: this Mac. Host: the friend's MacBook Pro (M1 Pro, 16 GB, macOS 26.7.3), on power.
Same Wi-Fi with Allow LAN. Job `j_20261222-174929_83b7`, 50 steps in 71 s. Sources: the
job's folder, the host's report and 5-second log, and this Mac's system log.

| # | Check | Result | Notes |
|---|---|---|---|
| 1 | Both `.dmg`s open without a blocking warning | Host ✅, renter ❌ | Renter: opened from a WhatsApp chat, blocked by macOS (below) |
| 2 | Pairing: the host shows Available | ✅ | LAN |
| 3 | Dataset check: 118 examples | ✅ | From the job's `started` event |
| 4 | Training: live chart, the Host menu matches | Partly | The host's icon changed; nobody noted whether the step counts matched |
| 5 | 30 s network drop: the job carries on | Not done | The longest gap between steps was 8 s |
| 6 | Done: loss first → final | ✅ | 4.62 → 1.01 |
| 7 | Adapter downloaded | ✅ | Byte-identical to the same 50-step job run on the renter's own Mac (Checkpoint D) |
| 8 | Try it: pirate only under Fine-tuned | Partly | The job's own comparison: pirate only in the fine-tuned answers. Try it ran at 17:55, but its answers weren't noted |
| 9 | Finish: the host's sessions folder is empty | ❌ Open | No Finish reached the host: 1.0 GB still there and the host Busy at 18:03 (below) |
| 10 | Unplug: Paused icon, the job ends with on_battery | Not done | "Only on power adapter" was off on the host |
| 11 | No terminal used on either Mac | ❌ | `xattr -cr` on the renter, because of check 1 |

**Check 1, the blocked app.** The kernel's log: "exec of …/PostLab denied since it was
quarantined by WhatsApp and created without user consent" (flags `0x0187`), four times from
17:29 to 17:34. The `.dmg` was the right one (its SHA-256 matches the build above) and
Gatekeeper accepts the app, so signing and notarization aren't the cause: macOS refuses to
run what a sandboxed app such as WhatsApp saved on its own. AirDrop or a browser
download avoids it.

**Check 9, the unfinished job.** The job's folder was moved from PostLab's storage to the
Desktop at 17:52:14, so the job left the Jobs list, and in the open job view Finish could do
nothing and say nothing. No Finish helper ran on the renter. Fixed after this build: an open
job can be finished even if its folder has moved, and Finish says why when it can't run. The
folder was copied back, so this job can still be finished from Jobs.

**Also noted by the host:** the status needs a click on the menu bar icon (only the icon
changes); five checkpoints with optimizer states take 1.0 GB until Finish; the engine kept
its memory and the model-download connection after the job (expected while the session is
open; to re-check after Finish).

### Run 2, 2026-12-24, with 0.2.1

Read afterwards from the three jobs' files on the renter's Mac and from the host's 0.4 report; nobody filled this in
during the run. 0.4 replaced 0.2.1 the same afternoon, so what is open here moves to [two-mac-0.4.md](two-mac-0.4.md).

| # | Check | Result | Notes |
|---|---|---|---|
| 1 | Both `.dmg`s, by browser or AirDrop: open with no terminal | Not noted | ✅ on the host with 0.4 |
| 2 | Host: from opening Share this Mac to a copied code, nothing unclear | Not noted | |
| 3 | Renter: from Add host to Train, no file path typed | Not noted | |
| 4 | The host's step count matches the renter's | Not noted | |
| 5 | 30 s network drop: the job carries on | ❌ | `j_20261224-144121_1e87` stopped after step 22 at 14:41 and was cancelled at 14:45; the host reports that 0.2.1 never reconnected. 0.4 does |
| 6 | Try it: pirate only under Fine-tuned | Partly | The job's own comparison: yes. Try it was opened at 14:51; its answers weren't noted |
| 7 | Finish: the host is "Ready for a job", its sessions folder empty | Not done | `j_20261224-144914_21af` finished training (100 steps in 110 s, 4.62 → 0.17) but not with Finish: the host's New key deleted its data. ✅ with 0.4 |
| 8 | Unplug: Paused, the job ends with "unplugged" | ✅ on the renter | `j_20261224-143453_cca4` ended at step 56 with `on_battery`. 0.2.1 has no Paused state, says the host |

**V1 is closed by 0.4,** where the drop, Finish and the unplug all work.
