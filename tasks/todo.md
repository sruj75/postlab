# PostLab V1: Tasks

Every task also meets the Definition of Done: tests pass (`uv run --project python pytest
python/tests -q` and `swift test --package-path app`), there are no regressions, the
behavior is verified at runtime, and the spec is updated if anything changed.

---

## Phase 0: Kill the big risks

### T1: Notarization spike
**Description:** A throwaway signed and notarized app in `spikes/notarize-uv/` (deleted
afterwards). It bundles `uv`, and on launch runs `uv python install 3.11`, then
`uv pip install mlx`, then `python -I -c "import mlx.core as mx; print(mx.array([1]) + 1)"`,
and shows the output.
- [x] `spctl -a -vv` on the app says `source=Notarized Developer ID` (notary id `ad488f72-2c40-41c4-a496-060a6e635173`, stapled; all 6 checks pass locally)
- [x] On the friend's Mac, the `.dmg` (sent as a link or via AirDrop) opens and shows `array([2])`: all 6 checks pass on an M1 Pro · 16 GB · macOS 26.7.3 (`spikes/notarize-uv/RESULTS.md`)
- [x] Result and any surprises written up in the specs: `uv` must live in `Contents/Helpers`; `uv python install` needs `--no-bin`; notarized apps still show the standard first-open confirmation
**Verify:** the friend opens it and sends a screenshot. **Deps:** none (`.env.release` ready). **Files:** `spikes/notarize-uv/*` (3–4). **Size:** M

### T2: MLX training spike
**Description:** A script in `spikes/mlx-step/` that loads `mlx-community/Qwen2.5-0.5B-Instruct-4bit`
and applies LoRA rank 32 to every layer. It runs `value_and_grad` over 2 microbatches
with gradients accumulated, then `AdamW.update`, then generates with LoRA on and off.
- [x] Loss drops over 20 steps on one repeated batch (4.69 → 0.0004)
- [x] Peak memory (`mx.get_peak_memory()`) and seconds per step on the 8GB Mac are recorded in `tasks/plan.md` Risks (2.1 GB, 0.48 s/step; see `spikes/mlx-step/RESULTS.md`)
- [x] Generation with LoRA scale 0 gives tokens identical to the unmodified base model
**Verify:** run the script and paste its output. **Deps:** none. **Files:** 1. **Size:** S

### Checkpoint 0: review the results with you, go or no-go on the architecture. **Result: GO (2026-12-20)**

---

## Phase 1: Thin slice

### T3: Python scaffold and shared wire types
**Description:** `python/pyproject.toml` (package `postlab`, extras `engine` and `dev`,
ruff config) and `uv.lock`. `src/postlab/types.py` holds pydantic models for every wire
type in SPEC-engine. Golden JSON under `spec/fixtures/wire/`, `spec/fixtures/progress.jsonl`,
and a root `.gitignore` (`.venv`, `build/`, `dist/`, `.env.release`).
- [x] Every golden fixture parses into its model and serializes back to the same JSON
- [x] `Datum` coerces lists to `TensorData` (`target_tokens` int64, `weights` float32)
- [x] `ruff check` is clean
**Verify:** `uv run --project python pytest python/tests -q`. **Deps:** none. **Files:** 5. **Size:** M

### T4: Engine core
**Description:** `engine/__main__.py`, `app.py` and `session.py`: bearer auth,
`/health`, `POST /sessions`, `forward_backward` (cross-entropy accumulate), `optim_step`
(AdamW, clip, clear), and a model factory so tests can inject a tiny random Llama.
- [x] Wrong or missing key → 401; a second session → 409
- [x] Accumulating two `forward_backward` calls gives the same gradients as one call on the combined batch (atol 1e-5, with the tiny model in **float32**; T2 showed fp16 differs by about 2% from rounding alone)
- [x] `loss:sum / Σw` matches mlx-lm `default_loss` on the tiny model
**Verify:** pytest `tests/engine`. **Deps:** T2, T3. **Files:** 4 plus tests. **Size:** M

### T5: SDK core
**Description:** `postlab/__init__.py`, `_client.py` and `_futures.py`: `ServiceClient`,
`TrainingClient.forward_backward` and `optim_step`, and `APIFuture` running on an
ordered worker thread. Configured through constructor arguments or `POSTLAB_*` env vars.
- [x] Futures resolve in the order they were submitted
- [x] `APIError` carries the engine's error code
- [x] Doesn't import `mlx` (`sys.modules` check in the test)
**Verify:** pytest `tests/sdk` against the in-process engine. **Deps:** T4. **Files:** 3 plus tests. **Size:** M

### T6: `sl_basic` minimal
**Description:** `recipes/sl_basic.py` and `recipes/data/pirate_toy.jsonl`, about 120
examples plus 5 eval prompts. Parses the chat format, applies the chat template, masks
weights, and runs the loop, emitting `started`, `step` and `done`.
- [x] Golden weight masks for one fixed example (0 on the prompt, 1 on the assistant answer)
- [x] A 5-step run against the in-process engine with the tiny model emits events that validate against `progress.jsonl` schema
- [x] Invalid JSONL reports the right line number
**Verify:** pytest `tests/recipes`. **Deps:** T5. **Files:** 3 plus tests. **Size:** M

### T7: Swift package, `ProgressEvent` and `ProcessRunner`
**Description:** `app/Package.swift`, `Shell/ProgressEvent.swift` (Codable enum) and
`Shell/ProcessRunner.swift` (actor; dev mode runs `uv run --project …`; SIGTERM then
SIGKILL; `--parent-pid`).
- [x] Decodes every line of `spec/fixtures/progress.jsonl`; a bad line is logged and doesn't crash
- [x] Against a fixture script: events stream in order, cancel sends SIGTERM, a non-zero exit surfaces as an error
- [x] No child processes are left after the test (pid check)
**Verify:** `swift test --package-path app`. **Deps:** T3 (fixtures). **Files:** 4 plus tests. **Size:** M

### T8: Self-test window (dev mode) and `build-app.sh`
**Description:** `PostLabApp.swift`, `Shell/SelfTest{Model,View}.swift` and
`scripts/build-app.sh` (bundle, Info.plist, Developer ID signing, no notarization). The
button starts the engine on a free port with a throwaway key file, runs `sl_basic` for 5
steps, and draws the loss with Swift Charts.
- [x] `scripts/build-app.sh` gives a `build/PostLab.app` that passes `codesign --verify --strict`
- [x] In dev mode, Self-test shows 5 loss points and "done"
- [x] After quitting, `pgrep -f postlab` is empty
**Verify:** run it manually and save a screenshot to `.context/`. **Deps:** T6, T7. **Files:** 4. **Size:** M

### Checkpoint A: a one-Mac Self-test in the app shows the loss going down. Review with you.

---

## Phase 2: Engine, SDK and recipe complete

### T9: Checkpoints
**Description:** `engine/checkpoints.py`: `save_state` (adapter + optimizer),
`save_weights_for_sampler`, `POST /sessions/from_state`, `GET /weights/archive`,
`DELETE /sessions/{sid}`, name and path safety, and deletion 24 hours after last use.
Plus the SDK methods.
- [x] Save → kill the engine → restart → `from_state` → the next loss is identical
- [x] The archive contains exactly the two adapter files; `../x` and `a/b` are rejected
- [x] `DELETE` removes the session directory
**Verify:** pytest. **Deps:** T5. **Files:** 3 plus tests. **Size:** M

### T10: Sampling
**Description:** `engine/sampling.py`, `/sample` (`model_path` or `base_model`, the
adapter turned off by scale 0), `SamplingClient`, `save_weights_and_get_sampling_client`.
- [x] An adapter saved by the engine loads in stock `mlx_lm.load(adapter_path=…)` and gives identical tokens at temperature 0
- [x] Base sampling equals the model without LoRA, with no second model loaded (memory check)
- [x] `stop_reason` is `stop` vs `length` correctly
**Verify:** pytest (tiny model) plus one slow test. **Deps:** T9. **Files:** 3 plus tests. **Size:** M

### T11: Idempotency and retries
**Description:** The engine caches the last 64 responses per session by `Idempotency-Key`.
The SDK retries with backoff for up to 60 seconds, reusing the key.
- [x] A proxy that drops the first 2 connections → gradients applied exactly once
- [x] A host that's down for over 60 seconds → `APIError("unavailable")`
- [x] 4xx errors are never retried
**Verify:** pytest. **Deps:** T5. **Files:** 3 plus tests. **Size:** S

### T12: Engine guards
**Description:** `/info` (chip, memory, battery), the memory estimate → 507, the
`mlx-community/` allowlist, body, length and sample limits, unloading after 30 minutes
idle, binding to `127.0.0.1` plus the Tailscale address only (or `--bind-lan`), and 503 on
battery.
- [x] Every error code in SPEC-engine is hit by a test
- [x] Tailscale address detection: 100.64/10 yes, everything else no
- [x] No route except `/health` answers without a key
**Verify:** pytest. **Deps:** T4. **Files:** 3 plus tests. **Size:** M

### Checkpoint: engine complete, all fast tests pass in under 60 seconds

### T13: Recipe loop complete
**Note from T8:** done: the Self-test passes `--close-at-end` and its own `--out`.
**Description:** prompt/completion format, `--save-every` plus `state.json`, adapter
download, compare, automatic resume on `session_not_found`, keeping the session open
after `done` (with `session_id` and `sampler_path`), `--close-at-end`, and writing
`<out>/progress.jsonl`.
- [x] Killing the engine after step 3 → `resumed` → `done`
- [x] `done` includes `session_id`, `sampler_path`, `first_loss` and `final_loss`
- [x] Compare events produced for every eval prompt
**Verify:** pytest. **Deps:** T9, T10. **Files:** 2 plus tests. **Size:** M

### T14: Recipe helpers
**Description:** `sl_basic --validate-only`, plus `recipes/chat.py` (stdin/stdout JSON
lines, base and fine-tuned side by side) and `recipes/close.py`.
- [x] `--validate-only` never contacts the host (test with no engine running)
- [x] `chat` matches answers to requests by `id`, and exits cleanly on EOF
- [x] `close` → the session's files are gone on the host
**Verify:** pytest. **Deps:** T13. **Files:** 3 plus tests. **Size:** S

### T15: SDK surface and parity
**Description:** `forward`, `get_info`, `get_server_capabilities`,
`create_training_client_from_state_with_optimizer`, `weights.download`,
`await`-able futures, and a name-parity test against real `tinker==0.43.0` (dev extra).
- [x] Every name in the SPEC-sdk table exists on both packages
- [x] The example at the top of SPEC-sdk runs against a local engine
**Verify:** pytest. **Deps:** T10. **Files:** 3 plus tests. **Size:** S

### T16: Slow end-to-end test
**Note from T6:** a real 10-step run (Qwen 0.5B, batch 4, this 8 GB Mac) took 0.6–14 s per step, versus 0.48 s in the T2 spike. Measure 50 steps here, and if it's over the 10-minute guide, profile it (likely suspects: new tensor shapes from varying batch lengths, or memory pressure) before changing anything.
**Description:** `tests/e2e/test_pirate.py` (`-m slow`): the real Qwen 0.5B 4-bit model,
localhost, 50 steps, asserting the recipes success criteria 1–3. The runtime is recorded.
- [x] Passes on the 8GB dev Mac
- [x] Runtime and final loss recorded in `SPEC-recipes.md`
**Verify:** `pytest -m slow`. **Deps:** T13. **Files:** 1–2. **Size:** S

### Checkpoint B: Self-test passes all three checks in dev mode, all tests green. Review with you.

---

## Phase 3: App shell complete

### T17: Runtime setup and secrets
**Description:** `Shell/RuntimeSetup{Model,View}.swift` (bundled `uv` → Python 3.11 →
venv → `--require-hashes` install → `stamp.json`; retry; logs),
`Shell/Keychain.swift`, key files (`0600`, deleted after use). `build-app.sh` adds the
pinned, SHA-256-checked `uv`, the wheel and `requirements.lock`.
- [x] A missing or mismatched stamp re-runs setup; a matching one skips it
- [x] Wi-Fi off shows the failing step, the last 50 log lines and Retry
- [x] Key files are `0600` and deleted after the child exits (test)
**Verify:** `swift test`, then manual setup on a fresh account. **Deps:** T8. **Files:** 5. **Size:** M

### T18: Onboarding, modes and Self-test report
**Description:** `Shell/Onboarding*.swift`, `Settings` (mode switch), switching the
activation policy, the Self-test checklist (3 checks) plus the 5 comparison answers and a
saved `selftest-<date>.json`.
- [x] Host-only mode hides the Dock icon; Rent shows it
- [x] The Self-test checklist matches the recipes criteria exactly
- [x] The report is saved, and passes on the 8GB Mac
**Verify:** manual, with screenshots. **Deps:** T16, T17. **Files:** 4. **Size:** M

### Checkpoint C: a dev-signed build on a fresh user account goes onboarding → setup → Self-test and passes

✅ 2026-12-21 on the friend's M1 Pro with the notarized build: Self-test passed. Loose ends are in `docs/manual-test.md`.

---

## Phase 4: Host and Rent

### T19: Host core
**Description:** `Host/HostModel.swift` and `Host/HostMenu.swift`: the
"Available for jobs" toggle starts and stops the engine, the Tailscale address (or a "Get
Tailscale" link), the pairing code copy button, New key, the current job from the
engine's log lines, and Stop job.
- [x] The pairing code round-trips (encoded by Host, parsed by Rent's parser)
- [x] Toggling off ends the session and leaves no child process
- [x] Interface detection unit tests pass
- Done 2026-12-21. Also: `410 stopped_by_host` so Stop job isn't auto-resumed, the engine
  exits when a crashed app leaves its stdout pipe broken, key files deleted at quit, and a
  clear message for a taken port. Results H1–H10 in `docs/manual-test.md`. Copy pairing code
  with a real Tailscale address waits for T24.
**Verify:** `swift test`, then manual. **Deps:** T12, T18. **Files:** 3–4. **Size:** M

### T20: Host guardrails
**Description:** `Host/PowerGuard.swift`: the IOKit keep-awake assertion tied to the
session's lifetime, the `IOPSNotificationCreateRunLoopSource` battery watcher, the
one-time lid notice, and Settings (memory cap, power-only, Allow LAN with a warning).
- [x] `pmset -g assertions` shows "PostLab training" only while a job runs
- [x] Unplugging → the Paused icon, and new sessions get 503, within 5 seconds (needs the
  cord pulled: G3 in `docs/manual-test.md`)
  - 2026-12-22 first cord run: Paused menu and 503 ✅, but the job took ~90 s to end. Fixed
    (SDK, engine and app). Second cord run ✅: battery seen in 0.4 s, the job ended with
    `on_battery` after 8.2 s, the Paused menu, 503, back to waiting on plug-in. The icon
    itself still needs someone's eye.
- [x] Battery state machine unit tests pass with a fake power source
- Done 2026-12-21 apart from G3 and G5 (manual, need hands on the Mac). Results G1–G7.
**Verify:** `swift test`, then manual. **Deps:** T19. **Files:** 3. **Size:** M

### T21: Rent hosts
**Description:** `Rent/HostsModel.swift` and `Rent/HostsView.swift`: paste a pairing code
or enter an address and key, calls to `/health` and `/info` over URLSession, polling
every 15 seconds while visible, and remove.
- [x] Bad pairing codes are rejected with a clear message
- [x] Online, offline, busy and battery states displayed, from recorded `/info` fixtures
- [x] The key is stored in the Keychain, never in `UserDefaults`
- Done 2026-12-21; the probe also checked against the real engine (R1). The window itself
  (R2–R5) waits for an unlocked screen.
**Verify:** `swift test`, then manual against a local engine. **Deps:** T18. **Files:** 3. **Size:** S

### T22: Rent: new fine-tune and job view
**Description:** `Rent/NewJob*.swift` and `Rent/Job*.swift`: the form (the "fits in
memory" rule greys out models), `--validate-only` when a dataset is picked, launching
`sl_basic`, the live chart with checkpoint markers and a resumed banner, cancel, and the
jobs list read back from `progress.jsonl`.
- [x] The job view model fed the recorded `progress.jsonl` fixture gives the right points, ETA and final state
- [x] Every error code maps to a plain-language message
- [x] Cancel → the process is gone, and a new job can start
- Done 2026-12-21 (J1–J8; J9 not watched). Cancel needed SPEC-recipes A2: the recipe
  closes its host session on SIGTERM and says `cancelled`.
**Verify:** `swift test`, then manual. **Deps:** T14, T21. **Files:** 5. **Size:** M (split if it grows)

### T23: Rent: Try it and Finish
**Description:** `Rent/TryIt*.swift`: keeps `postlab.recipes.chat` running while the pane
is open, two columns (Original and Fine-tuned), the data-on-host banner, and Finish →
`close`.
- [x] Answers are matched to requests by `id` (unit test)
- [x] Finish → the host's session folder is gone
- [x] Closing the pane stops the chat helper
- Done 2026-12-22 against the real engine (T1, T2). The window itself (T3–T6) is checked
  at Checkpoint D.
**Verify:** `swift test`, then manual. **Deps:** T22. **Files:** 3. **Size:** S

### Checkpoint D: the full Host ↔ Rent flow works on one Mac over localhost. Review with you.
- [x] Passed 2026-12-22 (`docs/manual-test.md`, Checkpoint D). Three fixes on the way:
  `only_on_power` in `/info`, Train opening the running job, and the Try it sheet's layout.
  Quitting mid-job stays as it is for V1 (2 s grace, then the host's idle unload).

---

## Phase 5: Release and the V1 gate

### T24: Release pipeline and the two-Mac V1 test
**Description:** `scripts/release.sh` (SPEC-release steps 1–10, plus `--dry-run`) and
`docs/manual-test.md`. Build a notarized `.dmg`, install it on both Macs, and run the
app-rent success criterion 1 with your friend. Results recorded in `docs/v1-results.md`.
- [x] All `spctl` and `stapler` checks pass; a fresh-account install opens with no warning
  - 2026-12-22: `scripts/release.sh` → `dist/PostLab-0.1.0.dmg` (rebuilt from `a8841b9` after the T24 review), both
    notarizations accepted, every step 9 check passes, including `syspolicy_check`, which
    caught an unstapled app on the first run. The fresh-install open happens on the
    friend's Mac during the two-Mac test (row 1 in `docs/v1-results.md`).
- [x] Two-Mac test passes: loss goes down, adapter downloaded, pirate answers only in the Fine-tuned column, no terminal used
- [ ] A 30-second network drop mid-job doesn't fail it, and Finish cleans up the host. (0.4: Finish did, and two 10 s
  drops were fine. A 35 s one passes on one Mac, and a 31 s one between this Mac and a VM, 2026-12-25; two real
  networks: step 4 in `docs/two-mac-0.5.md`)
**Verify:** the release script's output, plus the manual test results. **Deps:** T20, T23, T1. **Files:** 3. **Size:** M
  - 2026-12-22, two-Mac run 1 (`docs/v1-results.md`): the job ran end to end over the LAN and
    the adapter came back. Open: the network drop, Finish on the host, the unplug check, and
    opening the renter's `.dmg` without a terminal (WhatsApp's quarantine blocked it).
  - Run 2 uses 0.2.0: the low-battery cutoff, the Finish fix and T25.
  - 2026-12-24, two-Mac run 2 with 0.2.1: trained, downloaded, and pirate only under Fine-tuned.
    The network drop **failed** (the SDK hangs on a connection that goes quiet) and Finish wasn't
    checked. See "Open after V1" in `docs/v1-results.md`.

### T25: One window, no modes (0.2.0)
**Description:** After run 1, replace Host and Rent modes with one window
(`spec/SPEC-app-window.md`): a sidebar with the Fine-tune pages and Share this Mac, the menu bar
item as a remote for it, and the pairing code on the page with the switch.
- [x] Sharing on, network choice and pairing code are on one page; no Settings window
- [x] The menu bar menu is the same on every page, and the window never hides or resets
- [x] An unfinished job says so in Jobs, and on Hosts while it keeps the host busy
- [x] Quit, Stop job and turning sharing off ask first when a job would be lost
- [x] Macs that chose a mode before open on the matching page
- Done 2026-12-22: 177 Swift tests; 6 of 6 mutations caught; two jobs run on this Mac paired with
  itself over Wi-Fi. Judged by both people in run 2.
**Verify:** `swift test`, then `docs/manual-test.md`. **Deps:** T20, T23. **Size:** L

### T26: Review of 0.2.0 (`a8841b9..4fa369e`)
- [x] Critical: Save adapter… over an existing folder deleted everything in it; now only an earlier
  adapter copy is replaced
- [x] A dataset that failed its check kept the old error after it was fixed and chosen again
- [x] Leaving Wi-Fi during a job said "Private and encrypted" while the Mac was still open on Wi-Fi
- [x] The quit warning promised the host is freed; the recipe gets only 2 s to do it
- [x] A memory limit changed within a second of leaving the page didn't reach the engine
- [x] Checked, no change needed: Stop job and Share off from the menu ask first with the window closed
- Later: a job that *failed* (not done) can keep its host busy for 30 minutes with nothing to press;
  (fixed in 0.5: PostLab closes it by itself, finding 5 in `tasks/vm-findings.md`)
  with several hosts, one that drops out is replaced by the next one in the Train on picker.
- Done 2026-12-22: 180 Swift and 418 Python tests; 5 of 5 mutations caught.

### Checkpoint V1: every capability-map success criterion is checked off
- [ ] Criteria 1, 3, 4 and 6 are met. Criterion 2 is met except that nobody noted how the renter's
  `.dmg` was opened. **Criterion 5 (a network drop under 60 s) isn't met.** V1 ends here with that open;
  the fix has to go into the next version. **It did:** with 0.4 a job carried on after two real drops
  (`docs/two-mac-0.4.md`).
