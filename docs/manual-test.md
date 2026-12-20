# Manual test checklist (SPEC-app-shell)

Run on a release build (`scripts/build-app.sh`, no `POSTLAB_DEV_PYTHON_PROJECT`). Record the
date, Mac and result for each run. "No processes" means `pgrep -fl "postlab|Helpers/uv"` prints
nothing.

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
  Recheck at T19, which owns the app lifecycle.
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
