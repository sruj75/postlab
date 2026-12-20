# Manual test checklist (SPEC-app-shell)

Run on a release build (`scripts/build-app.sh`, no `POSTLAB_DEV_PYTHON_PROJECT`). Record the
date, Mac and result for each run. "No processes" means `pgrep -fl "postlab|Helpers/uv"` prints
nothing.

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
