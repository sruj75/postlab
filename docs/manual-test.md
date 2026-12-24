# Manual test checklist (SPEC-app-shell)

**Everything below was run on the Swift app (0.1 to 0.3), which was deleted on 2026-12-23.** It stays as a
record of what was checked; its commands and control names are from then. For 0.4: [two-mac-0.4.md](two-mac-0.4.md).

Run on a release build (`scripts/build-app.sh`, no `POSTLAB_DEV_PYTHON_PROJECT`). Record the
date, Mac and result for each run. "No processes" means `pgrep -fl "postlab|Helpers/uv"` prints
nothing.

## Checkpoint D: the full Host ↔ Rent flow on one Mac

Setup: the debug bundle (`scripts/build-app.sh`), two copies with
`open -n --env POSTLAB_DEV_PYTHON_PROJECT=$PWD/python build/PostLab.app`: one in Host mode
with hosting on (engine on `127.0.0.1:8790`), and one started with `--args -mode rent`. Since 0.2.0 there are no modes: one copy can share and
rent at once, paired with itself. Checks below that name a mode, the menu's controls or Settings
predate that; the same controls are on the Share this Mac page.
The argument overrides the saved mode without writing it.
To test a host on battery, "Only on power adapter" was off for the run.

| # | Check | Expected |
|---|---|---|
| D1 | Remove the old test host | The confirmation, then `rent.hosts` is `[]` (R5) |
| D2 | Add the Host copy by pairing code | Available, with chip, memory and cap (R2) |
| D3 | New fine-tune → pirate dataset | "118 examples · 7k tokens · 0 truncated" |
| D4 | Train | Opens the job straight away; Jobs lists it as Running with a badge |
| D5 | Host menu during the job | "Training a job", step, tokens, time, memory, Stop job; the sleep assertion held |
| D6 | Cancel | Cancelled with a `cancelled` line; the host not busy; the badge cleared |
| D7 | Quit Rent mid-job | The recipe closes its session; the host isn't left busy |
| D8 | A 50-step job | Loss goes down, the adapter is downloaded, the banner, Try it…, Finish… |
| D9 | Try it, two questions | Plain answers under Original, pirate ones under Fine-tuned |
| D10 | Done | `pgrep -f recipes.chat` finds nothing |
| D11 | Finish | The confirmation, "Finished …"; no session folder on the host; `/info` not busy; Host menu "Waiting for a job"; no sleep assertion |

### Results

**2026-12-22, dev Mac (Apple M2 MacBook, 8 GB, macOS 26.5.2), debug build, dev mode:**
- D1 ✅, D3 ✅, D5 ✅ "Training a job · Current job: Qwen2.5-0.5B-Instruct-4bit, Step 20 ·
  4,404 tokens · 0:40 · Memory in use: 0.5 GB · Stop job", with `PreventUserIdleSystemSleep`
  "PostLab training".
- D2 ❌ at first, then ✅. On battery, a host that allows battery jobs still showed "On
  battery: not taking jobs", because `/info` didn't say whether it takes them. `/info` now has
  `only_on_power`, and the app shows "Available (on battery)" (SPEC-engine, SPEC-app-rent).
  Older hosts without the field are treated as on-power-only.
- D4 ❌ at first, then ✅. Train stayed on the form, and Jobs didn't list the job until its
  first progress line. Two causes:
  - `navigationDestination(isPresented:)` starting out true doesn't push on macOS. Jobs now
    uses `NavigationStack(path:)`.
  - Jobs skipped a job with no `progress.jsonl` yet. It now lists the running job.
- D6 ✅ Cancelled at step 25; the host was free and the badge gone.
- D7 ✅ The session was deleted within the 2 s grace and the host wasn't busy. The job is
  listed as Stopped, because the app quit before the `cancelled` line. Decision for V1: keep
  this. If a step outlasts the 2 s, the host's 30-minute idle unload frees it.
- D8 ✅ `j_20261222-005603_ea70`: loss 4.62 → 1.01 (22% of the start), and the adapter
  has `adapter_config.json` and `adapters.safetensors`.
- D9 ✅ "Where is the treasure buried?": Original gave a long non-answer; Fine-tuned said "Aye,
  Near the bank, matey, where yer gold was originally buried. Arr!" "How do I make a cup
  of tea?": a numbered recipe vs. "Ahoy! Steep yer leaves in hot water fer nine minutes, then
  drink up, matey." Four faults, fixed:
  - the second answer wasn't scrolled into view; the newest question now scrolls to the top
    when it's sent and again when its answers arrive;
  - the sheet grew with the chat until Send went below the window; it now has a fixed
    ideal size that fits the window at its default size;
  - with no answers yet, the column headers bunched up on the left;
  - Markdown in answers showed as `**…**`. Answers (here and in the compare grid) now
    render inline Markdown, and links in them aren't clickable, since they come from the host.

  Re-checked on a second 20-step job (`j_20261222-010821_6d5f`, loss 4.62 → 1.96): even
  columns before any answer, the newest question at the top, the sheet the same size
  empty and with two answers.
- D10 ✅. D11 ✅ "Finished 22 Dec 2026 at 1:03 AM: this job's data was deleted from
  127.0.0.1:8790. The adapter on this Mac stays."; the sessions folder was empty; `/info`
  `busy: false`; the menu said "Waiting for a job"; no assertion.
- Not run: J9 (the form re-picking a freed host), R4 (New key on the host), G5 (the
  slider by hand). Each is unit-tested. G3 (pulling the cord) moves to the two-Mac test.

## Checkpoint C: fresh account, notarized build

Build: `dist/PostLab-0.1.0-checkpoint-c.dmg` from commit `bc8fadd`. SHA-256 `75146bf6…3589e28`.
Notarization `0a84de6a-909c-409d-b762-4f592d1e8b8c` was accepted and stapled; `spctl` reports
`Notarized Developer ID` for the `.dmg` and the app.

Steps for the tester, on a macOS user account that has never run PostLab:
1. Open the `.dmg` and drag PostLab to Applications. Open it, and confirm macOS's
   first-open prompt. Expected: it is never blocked.
2. O1: "What do you want to do?" appears, with the Dock icon shown. Click **Host my Mac**.
3. S1: "Setting up PostLab" ticks off 3 steps, a few minutes on Wi-Fi.
   - Optional S3 first: turn Wi-Fi off before clicking, check the failure screen, turn Wi-Fi
     on and press **Retry**.
4. O3: the Dock icon disappears; the menu bar shows the PostLab chip icon.
5. O2: "PostLab is ready" appears. Click **Run Self-test**. In the Self-test window, click
   **Run Self-test** (50 steps). It needs about 1 GB for the model and around 5 minutes.
6. O6: "Self-test passed" shows 3 ✅ rows and 5 answers.
7. O5: menu bar → Settings… → **Rent compute**. The Dock icon appears.
8. Menu bar → Quit PostLab. `pgrep -fl "postlab|Helpers/uv"` should print nothing.

Send back:
- a screenshot of the Self-test window;
- `~/Library/Application Support/PostLab/selftest-*.json`;
- `~/Library/Logs/PostLab/setup.log`;
- if anything failed, the `postlab.*.log` files in the same folder.

### Results

**2026-12-21, the friend's Mac (Apple M1 Pro, 16 GB, macOS 26.7.3). First PostLab install on
that account. The account wasn't new, but it had never had PostLab or its runtime.** The
tester sent a report, logs and 16 screenshots.
- Install: the notarized `.dmg` opened and wasn't blocked.
- O1 ✅ the mode choice screen. O2 ✅ Host my Mac, then setup, then "PostLab is ready", then Run Self-test.
- S1 ✅ setup ran all 3 steps from scratch. Python 3.11.18 installed in 3.6 s; the packages
  took 6 min 18 s to download on that connection. 48 packages installed, hashes checked, `setup finished`.
- O3 ✅ the menu bar item shows "PostLab: Host mode" with Open, Run Self-test, Settings and Quit.
- O6 ✅ "Self-test passed": loss 4.62 → 1.01 (78% lower), adapter saved, fine-tuned 5 of 5
  pirate against base 0 of 5. Report `passed: true`, `elapsed_s` 132.3, host Apple M1 Pro 16 GB.
  The losses match the M2 runs exactly, every step, so training is deterministic across these two Macs.
- Quit ✅ re-run correctly afterwards (new screenshot): `pgrep -fl "postlab|Helpers/uv"`
  printed nothing.
- Not covered: O5 (switching to Rent in Settings), the Dock icon itself, S3 (Wi-Fi off) and Retry.
- Seen in the screenshots: in Host mode (`.accessory`), windows open without focus. The traffic
  lights are grey and the default button isn't highlighted until the window is clicked. That's
  for T19: activate the app whenever it opens a window. Also, the base answers stop mid-sentence
  at the 64-token compare limit, which is expected but could look like a bug.

### Tester feedback, and what changed (2026-12-21)

1. "The chip icon menu has no option to switch to Rent mode." The switch was only in
   Settings…, and Settings… opened *behind* the current app, so it looked like it did
   nothing (reproduced here through the menu bar item).
   - Fix: the menu now has a direct **Switch to Rent mode / Switch to Host mode** item.
     Checked both ways here: `UIElement` → `Foreground` with the Dock tile appearing, then back.
   - Windows opened from the menu are also ordered to the front on the active Space.
   - Still open: over a *full-screen* app, Settings… still opens on another Space. Left for T19.
2. "The Dock icon didn't disappear while running the Self-test." Not reproduced on the dev Mac
   (macOS 26.5.2). Driven through the same path (no mode → Host my Mac → Run Self-test →
   training), the app stayed `UIElement` with no Dock tile at every stage, and no Python
   process appeared in the Dock either. The tester's Mac runs macOS 26.7.3. Needs a recheck there.
3. Wording: the Self-test now says "a few minutes, plus a one-time 300 MB model download"
   (it was "about 5 minutes"; measured runs were 2.2 and 2.5 minutes). The checklist explains
   it checks style, not facts. The answers table notes that answers stop at 64 tokens.
4. Logs: "PyTorch was not found" is silenced (`TRANSFORMERS_NO_ADVISORY_WARNINGS=1`). The
   Hugging Face "unauthenticated requests" notice remains; I couldn't find where it's emitted.
5. "Friends already have MLX installed, so reuse it." Not adopted for V1; see the reply to the user.

## Rent: Try it and Finish (T23)

| # | Check | How | Expected |
|---|---|---|---|
| T1 | Real flow, no UI | `POSTLAB_REAL_ENGINE=1 swift test --filter jobTryItAndFinish` | A 2-step job, two Try it questions answered in both columns, Finish → `deleted`, the host not busy, Finish again → already gone |
| T2 | Session folder | After T1, list `~/Library/Application Support/PostLab/host/sessions/` | No folder for that session |
| T3 | Banner and buttons | Open a Done job | "Your data stays on <host> until you click Finish (auto-deleted after 24 h).", Try it…, Finish… |
| T4 | Try it | Try it… → ask "Where be the treasure?" | A spinner in each column, then a plain answer under Original and a pirate one under Fine-tuned |
| T5 | Closing stops the helper | Done | `pgrep -f recipes.chat` finds nothing |
| T6 | Finish | Finish… → Finish | The confirmation, then "Finished …: this job's data was deleted from <host>"; Hosts shows it Available |

### Results

**2026-12-22, dev Mac (Apple M2, 8 GB, macOS 26.5.2):**
- T1 ❌ at first: Finish failed with "unrecognized arguments: --parent-pid". The launcher
  adds it to every module, and `close` didn't take it. Fixed, with a Python test that
  every recipe the app launches accepts it. Then T1 ✅ (32 s).
- T2 ✅ (the only folders left were from the two failed runs, where Finish had errored;
  I removed them).
- T3–T6 ✅ at Checkpoint D (D8–D11 above). Before that, the logic behind them was
  unit-tested:
  - answers matched by `id`, including answers that arrive out of order;
  - error answers in plain language, and a helper that dies saying why;
  - closing stops the helper and removes its key file;
  - Finish's three outcomes;
  - writes to a helper that stopped reading fail instead of killing the app (SIGPIPE).

## Rent: new fine-tune and job view (T22)

Setup: a standalone engine on `127.0.0.1:8796` (its own key file), added in Rent → Hosts
with "Enter the address and key instead"; the debug build in dev mode.

| # | Check | How | Expected |
|---|---|---|---|
| J1 | Form | New fine-tune | The host with chip and memory; the three suggestions with ~1/~2/~6 GB, too-big ones greyed out |
| J2 | Dataset check | Choose… → `pirate_toy.jsonl` | "118 examples · 7k tokens · 0 truncated" (real `--validate-only`) |
| J3 | Train | Steps 20 → Train | Opens the job: live chart, "Step N of 20", tokens/s, ETA, a dashed line at checkpoint 10 |
| J4 | Done | Wait | Loss first → final, Adapter + Show in Finder, the compare grid with pirate answers only under Fine-tuned |
| J5 | Cancel | Steps 100 → Train → Cancel after a few steps | "Cancelling…" (button disabled), then Cancelled; `cancelled` is the last line of `progress.jsonl`; the host's `/v1/info` says `busy: false` |
| J6 | New job after cancel | Train again straight away | It starts (the host is Available) |
| J7 | Jobs list | Jobs | Newest first, with model, date, host, status and final loss |
| J8 | Delete | Right-click a job → Delete… → Delete | The confirmation text, then the folder is gone |
| J9 | Host frees up | New fine-tune open while the host is Busy; end that session | Within 15 s the host is chosen in the form |

### Results

**2026-12-21, dev Mac (Apple M2, 8 GB, macOS 26.5.2):**
- J1 ✅ (all three fit: the cap is 6.0 GB, and the 7B needs 5.99).
- J2 ✅. J3 ✅ "Step 10 of 20 · 64 tokens/s · about 34 secs left".
- J4 ✅ loss 4.62 → 1.96 after 20 steps; e.g. "Arr, matey, a fine port on the river."
- J5 ❌ at first, then ✅ after three fixes:
  1. The host stayed Busy: the recipe never closed its session. This led to SPEC-recipes A2.
  2. The app no longer cancels its reading task. It SIGTERMs the recipe and keeps reading
     until the recipe exits.
  3. Python died mid-cleanup from a second SIGTERM forwarded by uv. Repeats are now ignored.

  After the fixes: Cancelled at step 8, and the host was free about 1 s later.
- J6 ✅, J7 ✅, J8 ✅.
- J9 ⏳ the window was closed during the run (the Mac was in use), so this wasn't watched.
  It's a short `.task` loop like the one in Hosts.
- Found on the way:
  - The Jobs row couldn't be selected while a job ran. `.badge` came after `.tag`, which
    hid the tag from the List, and a programmatic switch to Jobs bounced back. The badge
    also made VoiceOver read the row as "1"; it now reads "Jobs, 1 running".
  - The Add host sheet had no visible title. It now shows "Add host".
- Quitting mid-job gives the recipe 2 s. On this Mac a step can take longer, so a quit
  mid-step left the session for the host's idle unload (documented in SPEC-app-rent).

## Rent hosts (T21)

| # | Check | How | Expected |
|---|---|---|---|
| R1 | Real engine over HTTP | `POSTLAB_REAL_ENGINE=1 swift test --filter probeAndStopJob` | Online with the right key, "Key not accepted" with a wrong one, Stop job's DELETE understood, Offline once the engine stops |
| R2 | Add host by code | Rent mode → Hosts → Add host…, paste a code from a Host-mode Mac | The host appears with chip, memory, cap and Available |
| R3 | Bad code | Paste `hello`, then a code cut short | The matching message from `PairingProblem`, nothing added |
| R4 | New key on the host | Host presses New key | Within 15 s: "Key not accepted: pair again"; re-adding the new code fixes it without a duplicate |
| R5 | Remove | Trash button → Remove | Gone after relaunch; `security find-generic-password -s com.srujan.postlab -a rent-host-<id>` finds nothing |

### Results

**2026-12-21, dev Mac (Apple M2, 8 GB, macOS 26.5.2):**
- R1 ✅ (2.0 s).
- R3 ✅ (in T22: `hello` gives "That isn't a PostLab pairing code…"; an empty key gives
  "There's no key…"). R2 ✅ by address and key (`127.0.0.1:8796`): Available, "Apple M2,
  8 GB · takes models up to 6.0 GB · macOS 26.5.2"; `rent.hosts` holds no key.
- R5 ✅ at Checkpoint D (D1). R2 by code ✅ at Checkpoint D (D2).
- R4 ⏳. Earlier the screen was locked, so the window's controls couldn't be driven
  or seen. The logic behind them is unit-tested (pairing
  problems, persistence with the key only in the key store, re-pairing, removal, statuses
  from recorded `/info` answers through a stubbed URLSession).

## Host guardrails (T20)

Same setup as T19.

| # | Check | How | Expected |
|---|---|---|---|
| G1 | Keep awake only during a job | `pmset -g assertions \| grep "PostLab training"` before, during and after a renter job | Absent, present (`PreventUserIdleSystemSleep`), absent |
| G2 | Lid notice | `defaults delete com.srujan.postlab host.lidNoticeShown`, turn hosting on (MacBook) | "Keep the lid open while hosting" once; not again after OK |
| G3 | Unplug mid-job | Pull the power cord during a job, "Only on power adapter" on | Within 5 s: the icon shows Paused, the menu says "Paused: on battery", a new job gets `503 on_battery`. The running job ends with `on_battery` one step after the unplug (a step in flight can't be interrupted). Plug in: back to "Waiting for a job" |
| G4 | Allow LAN | Settings → Allow LAN on, then off | The engine restarts with `--bind-lan`, `lsof -iTCP:8790 -sTCP:LISTEN` shows `*:8790`; off: `127.0.0.1:8790` only |
| G5 | Memory slider | Settings → move the slider | A second after it rests, the engine restarts with the new `--max-model-gb` |
| G6 | Icon during a job | Watch the menu bar during a job | Alternating bolt icon; app memory stays flat (`ps -o rss=`) |
| G7 | Crash mid-job | `pkill -9 -x PostLab` during a job | The assertion and the engine are gone within a few seconds |
| G8 | Low battery, power-only off | Settings → "Only on power adapter" off (the caption names 30% and 40%). Unplug: above 40% the menu still says "Waiting for a job". For the cutoff without draining the battery: during a job, `curl -X DELETE -H "Authorization: Bearer $KEY" "http://127.0.0.1:8790/v1/sessions/$SID?reason=low_battery"`. Optional: let it drain to 39%, then 30% | The renter's job ends with "The host Mac's battery got low." (`low_battery`, no retries). Below 40%: the menu says "Paused: battery low", a new job gets `503 low_battery`, Hosts says "Battery low: not taking jobs". At 30% a running job ends one step later. Plug in: back to "Waiting for a job" |

### Results

**2026-12-21, dev Mac (Apple M2 MacBook, 8 GB, macOS 26.5.2), debug build, dev mode:**
- G1 ✅ 0 before; `pid …(PostLab): PreventUserIdleSystemSleep named: "PostLab training"`
  during a 30-step job; 0 three seconds after `done`.
- G2 ✅ the alert showed with the spec's text; `host.lidNoticeShown` = 1 afterwards.
- G4 ✅ `*:8790` with Allow LAN on, `127.0.0.1:8790` after turning it off. Opening
  Settings didn't restart the engine.
- G6 ✅ after a fix. The first version animated with `TimelineView`, and during a job the
  app climbed to 72% CPU and 8.3 GB, and its menu bar item disappeared (which also left the
  assertion held, probably because the busy main thread never handled the job-ended line).
  With a 1 s task instead: 15–33 MB,
  ~0% CPU through a whole job, menu bar item present. The icon itself wasn't seen: the
  display was asleep.
- G7 ✅ during the runaway above: `pkill -9` → no assertion, no engine.
- G5 ⏳ the slider couldn't be moved through Accessibility once the display slept (the
  window's AX tree went empty). Its logic is unit-tested; it found a real bug on the way: it
  used `onEditingChanged`, which keyboard and VoiceOver changes never call.
- G3, 2026-12-22, first run ❌ (cord pulled at step 25 of a 300-step job, 0.5B model):
  - ✅ the menu said "Paused: on battery. Plug in to take jobs."; a new session got
    `503 on_battery`; plugging back in went back to "Waiting for a job".
  - ❌ the job ended ~90 s after the unplug instead of one step. Two causes:
    1. The SDK retried `503 on_battery` for its whole 60 s budget, as if the host were briefly
       down. It no longer retries it (SPEC-sdk).
    2. The engine's one worker ran the stop after every call already queued. On battery that
       took over 15 s, so the app showed "Couldn't stop the job: The request timed out." A
       stop with a reason now marks the session at once, so queued calls fail
       (SPEC-engine). The app's timeout is now 120 s, and the notice clears when the job ends.
  - ❌ `/info` took 6.4 s to say `on_battery`: it waited behind the step. It now runs off the
    worker.
  - Re-run on AC with the same stop the app sends (`DELETE …?reason=on_battery`), before and
    after the fixes: `/info` during a step 6.4 s → 0.8 s; the stop 5.1 s → 3.5 s (the step in
    flight); the job ended 66 s → 4.7 s after the stop, with `on_battery`.
- G3, 2026-12-22, second run with the cord after the fixes ✅ (step 17 of 300, steps 2–4 s):
  - `/info` said `on_battery` 0.4 s after the unplug;
  - the job ended with `on_battery` 8.2 s after it: the step in flight, then the process
    exiting (about 1 s, measured on AC);
  - the menu said "Paused: on battery. Plug in to take jobs."; a new session got `503 on_battery`;
  - plugged back in: "Waiting for a job" after 2.7 s, `busy: false`.
  - ⏳ the icon itself: a script can't see it (its accessibility name is always "PostLab"),
    so it needs someone's eye.

## Host core (T19)

Run against the real engine in dev mode: `scripts/build-app.sh --debug`, then
`open -n --env POSTLAB_DEV_PYTHON_PROJECT=$PWD/python build/PostLab.app` with mode `host`.
`scripts/menu.sh list` prints the menu; `scripts/menu.sh click "<item>"` presses an item.
A renter job is `sl_basic` run from `python/` with `--host http://127.0.0.1:8790` and a copy
of the engine's key file (made with `umask 077`; reading the Keychain item with `security`
pops up a permission prompt).

| # | Check | How | Expected |
|---|---|---|---|
| H1 | Toggle on | Available for jobs | Engine on 8790 with `--max-model-gb` (75% of RAM) and `--only-on-power`; one `0600` key file; menu says "Waiting for a job" |
| H2 | No Tailscale | H1 on a Mac without Tailscale | "Tailscale not found → Get Tailscale" instead of the address and Copy pairing code |
| H3 | Current job | Start a renter job | "Training a job", the base model, step, running tokens, elapsed time, memory |
| H4 | Stop job | Press it mid-job | The renter prints `error: stopped_by_host: The host stopped this job.` and exits; the menu goes back to "Waiting for a job" |
| H5 | Toggle off mid-job | Press Available for jobs mid-job | The renter gets the same error; no engine, no key file, port 8790 free |
| H6 | New key | Press it while on | The engine restarts; the old key gets 401, the new one 200; one key file |
| H7 | Switch to Rent | While on | The engine stops; Dock icon appears |
| H8 | Quit while on | `osascript -e 'quit app "PostLab"'` | Quits at once; no processes, no key files |
| H9 | Port taken | Something else on 8790, then toggle on | "The engine stopped (exit code 1): Port 8790 is already in use by another app. Quit that app, then try again." Toggling on again after freeing it works |
| H10 | App crash | `pkill -9 -x PostLab` while on | The engine exits within a few seconds; the key file is swept at next launch |

### Results

**2026-12-21, dev Mac (Apple M2, 8 GB, macOS 26.5.2), debug build, dev mode:**
- H1 ✅ `--max-model-gb 6.0 --only-on-power`, key file `-rw-------`. H2 ✅ (no Tailscale here).
- H3 ✅ "Current job: Qwen2.5-0.5B-Instruct-4bit, Step 10 · 2,197 tokens · 0:14, Memory in
  use: 0.5 GB".
- H4 ✅ at step 25. Before this the renter's auto-resume turned Stop job into a confusing
  `checkpoint_not_found` (the delete had removed the checkpoints too), which is why the
  engine now answers `410 stopped_by_host`.
- H5 ✅ H6 ✅ H7 ✅ H8 ✅ (0.1 s, 5 of 5 runs with no key file left; the first run had left
  one, fixed in `ProcessRunner.stopAll(waitingUpTo:)`).
- H9 ✅ after a fix: it first showed the opening lines of a Python traceback.
- H10 ✅ engine gone in about 1 s. Before the fix it ran on with every request failing
  with 500: its goodbye log line hit the dead app's pipe (`BrokenPipeError`), which killed
  the watcher thread before it could exit. Fixed in `postlab._parent`, with a test.
- Not checked here: Copy pairing code with a real Tailscale address (no Tailscale on this
  Mac; covered by unit tests, and by T24 on two Macs). The icon change was only checked
  through the code, as the screen was locked.

## Onboarding, modes and Self-test (T18)

| # | Check | How | Expected |
|---|---|---|---|
| O1 | First launch asks for a mode | `defaults delete com.srujan.postlab mode`, launch | "What do you want to do?" with Host my Mac / Rent compute; Dock icon shown |
| O2 | Picking a mode goes to setup, then the done screen | Click a card | Setup (if needed), then "PostLab is ready" with Run Self-test / Skip for now |
| O3 | Host hides the Dock icon | Pick Host, or `defaults write com.srujan.postlab mode -string host` | `lsappinfo info -only ApplicationType -app com.srujan.postlab` → `UIElement`; menu bar item present |
| O4 | Rent shows it | Same with `rent` | `Foreground` |
| O5 | Switch in Settings | Menu bar → Settings… → change mode | The Dock icon appears or disappears at once |
| O6 | Self-test checklist and report | Run Self-test (50 steps) | 3 ✅ rows, 5 answers with pirate flags, report saved with `passed: true` |

### Results

**2026-12-21, dev Mac (Apple M2, 8 GB), release build 0.1.0:**
- O1 ✅ `Foreground` with no mode set. The window couldn't be captured: the screen was locked.
- O3 ✅ `UIElement`. O4 ✅ `Foreground`.
- O6 ✅ release build in Host mode, 50 steps: "Self-test passed". Loss 4.62 → 1.01 (78%
  lower), adapter saved, fine-tuned 5 of 5 pirate against base 0 of 5. Report
  `selftest-2026-12-20T22-27-06Z.json` saved with `passed: true`. Snapshot
  `.context/t18-selftest-checklist.png`. No key files and no processes left. That run
  revealed that `elapsed_s` was missing, because the report is written on `done` while the
  recipe is still exiting. Fixed, with a test.
- O6 rerun after the fix: `selftest-2026-12-20T22-38-44Z.json`, `passed: true`, `elapsed_s` 150.5.
- ⚠️ Once, right after that Self-test with its window open, the first AppleScript quit was
  ignored and a second one quit cleanly. Three idle launch-and-quit cycles didn't reproduce it.
  **Explained at T19:** the test script had left the menu bar menu open (Escape doesn't close
  a menu opened through Accessibility), and an open menu holds back Apple Events. Sampling
  the app showed it inside `NSMenuTrackingSession`. Not a PostLab bug; `scripts/menu.sh`
  now closes the menu with `AXCancel`.
- O2 and O5 need clicks. Still to do with the screen unlocked, and at Checkpoint C.

## Runtime setup (T17)

| # | Check | How | Expected |
|---|---|---|---|
| S1 | First launch runs setup | No `~/Library/Application Support/PostLab/runtime` | 3 steps tick off, then the Self-test screen. `runtime/stamp.json` written |
| S2 | Matching stamp skips setup | Quit and relaunch | Straight to Self-test; `setup.log` gains no lines |
| S3 | Setup failure with no network | Stamp mismatched, uv cache moved aside, app run as `sandbox-exec -p '(version 1)(allow default)(deny network-outbound (remote ip "*:*"))' PostLab.app/Contents/MacOS/PostLab` (or turn Wi-Fi off) | The failing step is marked, the last 50 lines show uv's network error, plus a Retry button and the log path. No stamp |
| S4 | Recovery | Quit S3, restore the network, relaunch (or press Retry) | Setup runs again from step 1 and finishes |
| S5 | Quit during setup | Delete the stamp, launch, quit while `uv pip install` runs | No processes; no stamp; the next launch runs setup again |
| S6 | Self-test on the runtime | `open -n --env POSTLAB_SELFTEST_AUTORUN=50 build/PostLab.app` after setup | Passes all 3 checks; no `*.key` in `run/`; no host sessions; no processes after quit |
| S7 | Nothing outside our folders | After S1 | `~/.local/bin` unchanged |

### Results

**2026-12-21, dev Mac (Apple M2, 8 GB, macOS 26.5.2), build 0.1.0, wheel `f67b6405…`:**
- S1 ✅ cold cache: about 1.5 minutes. Python 3.11.18 installed in 3.2 s. Runtime 467 MB, uv cache 419 MB.
- S2 ✅ (screenshot `.context/t17-relaunch.png`).
- S3 ✅ simulated with `sandbox-exec`: "Install PostLab and MLX failed: uv exited with code 2",
  `tcp connect error … Operation not permitted` (screenshot `.context/t17-setup-failed.png`).
  The Retry button wasn't clicked here: System Events couldn't reach the window. Retry is
  covered by `retryRunsSetupAgainFromTheStart`.
- S4 ✅ relaunch re-ran all 3 steps and downloaded the packages again.
- S5 ✅ no processes after quit, no stamp; the next launch finished setup.
- S6 ✅ 50 steps, loss 4.619 → 1.015, adapter saved, pirate 5/5 against base 0/5. No key
  files, no host sessions, no processes.
- S7 ✅ the only entry, `python3.11`, dates from August, before PostLab.

Still to do on a **fresh macOS user account** (Checkpoint C): S1, S3 with Wi-Fi really off, and S6.
