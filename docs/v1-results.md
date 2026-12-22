# V1 two-Mac test (T24)

The V1 gate: SPEC-app-rent success criteria 1–3 on two real Macs, from the notarized
`.dmg`, with no terminal on either Mac. **Host** = the friend's Mac (rents out its time);
**Renter** = your Mac (sends the job).

## Build

| | |
|---|---|
| File | `dist/PostLab-0.1.0.dmg` |
| SHA-256 | `7cb42ef83a37fa07b68133e4aae10d6d230b757fe25f740c5eaa79595298edad` |
| Commit | `a8841b9` (2026-12-22, after the T24 review) |
| Notarization | app `20e623de-ba02-4d1f-98f1-6d1e751348c7`, `.dmg` `19b0c3c0-9d49-47f0-904a-cba0311c0ee4`: both Accepted and stapled |
| Checks | `spctl`: Notarized Developer ID (the `.dmg`, the app, and a quarantined copy); `stapler validate` passes for both; `syspolicy_check distribution`: "App passed all pre-distribution checks" |

Check the download on each Mac: `shasum -a 256 PostLab-0.1.0.dmg` should print the SHA-256
above. (Optional: it's the one terminal command, and it isn't part of the test.)

A Mac that ran an earlier PostLab build sets up its Python runtime again on first launch:
the runtime is tied to the wheel's SHA-256, and this wheel is new.

## Before you start

1. **Both Macs:** download the `.dmg` through a browser or AirDrop (so macOS quarantines it,
   like a real download), open it and drag PostLab to Applications. Opening it should show
   at most macOS's usual "downloaded from the Internet" question, never "cannot be opened".
   **Not from a WhatsApp chat:** macOS refuses to run apps from a `.dmg` opened there (see
   Run 1).
2. **Networking**, one of:
   - **Tailscale (recommended):** install it on both Macs and sign in to the same tailnet.
     The Host's pairing code then uses its Tailscale address, and traffic is encrypted.
   - **Same Wi-Fi, no Tailscale:** on the Host, Settings… → **Allow LAN**. The menu then
     says "On the LAN: the key travels unencrypted", and the code uses the Wi-Fi address.
     Only do this on a network you trust.
3. **Host:** plugged in, lid open.

## Steps

**Host (friend):**
1. Open PostLab → **Host my Mac** → let setup finish (a few minutes the first time).
   Self-test is optional.
2. Menu bar icon → **Available for jobs** on → **Copy pairing code**. Send it to the renter
   over a private chat. It contains the key, so treat it like a password.

**Renter (you):**
3. Open PostLab → **Rent compute** → **Hosts** → **Add host…** → paste the code. The host
   shows **Available**, with its chip and memory.
4. **New fine-tune:** pick the host and **Qwen2.5-0.5B-Instruct-4bit**. Choose… → press ⌘⇧G
   and go to `/Applications/PostLab.app/Contents/Resources/pirate_toy.jsonl`. It should say
   "118 examples · 7k tokens · 0 truncated". Set **Steps** to 50 → **Train**.
5. The job opens: the loss chart updates and the step count goes up. The Host's menu shows
   "Training a job" with the same step.
6. **Network drop (criterion 2):** at around step 20, turn Wi-Fi off on the renter's Mac,
   count 30 seconds, and turn it back on. The chart pauses, then carries on without an
   error.
7. When it's **Done**: note the first → final loss, then **Show in Finder** (the `adapter`
   folder has `adapter_config.json` and `adapters.safetensors`). To keep a copy elsewhere,
   hold ⌥ while dragging: a plain drag moves the job out of PostLab, and it's no longer
   listed.
8. **Try it…** → ask "Where is the treasure buried?" and one question of your own. Pirate
   talk should appear only under **Fine-tuned**. Click **Done**.
9. **Finish…** → **Finish**. It says "Finished …: this job's data was deleted from <host>".

**Host (friend):**
10. Finder → Go → Go to Folder… → `~/Library/Application Support/PostLab/host/sessions/`.
    It should be empty (criterion 3). The menu says "Waiting for a job".
11. **Unplug check (G3, optional but wanted):** the renter starts another job (20 steps is
    plenty). Once it's training, the friend pulls the power cord. Within a few seconds the
    menu bar icon shows **Paused** (Settings → "Only on power adapter" must be on), the menu says "Paused: on battery", and the renter's job
    ends with "The host went on battery and stopped this job." Plug back in → "Waiting for
    a job".
12. Afterwards, the Host clicks **New key**, so the code that was sent stops working.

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

### Run 2: the open checks

| # | Check | Result | Notes |
|---|---|---|---|
| 1, 11 | The renter's `.dmg`, by browser or AirDrop: opens with no terminal | | |
| 4 | The Host menu's step matches the renter's | | |
| 5 | 30 s network drop: the job carries on | | |
| 8 | Try it: pirate only under Fine-tuned | | the answers |
| 9 | Finish: the host's sessions folder is empty | | |
| 10 | Unplug: Paused icon, the job ends with on_battery | | |

Date and anything odd:
