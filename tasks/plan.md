# Implementation Plan: PostLab V1

Source spec: `spec/capability-map.md`, plus `spec/SPEC-{engine,sdk,recipes,app-shell,app-host,app-rent,release}.md`.
Tasks are tracked in `tasks/todo.md`.

## Overview

PostLab V1 proves one LoRA fine-tune job end to end between two Apple Silicon Macs,
driven only from a notarized macOS app:
- a Python MLX engine on the host;
- a Tinker-compatible SDK and the `sl_basic` recipe on the renter's Mac;
- a SwiftUI app that runs those processes and hosts Self-test, Share this Mac and the Fine-tune pages (one window since 0.2.0).

## Architecture decisions (from the approved specs)

- **The engine is Python (`mlx-lm`), run by the app as a child process.** The app is
  SwiftUI, built with SwiftPM and `scripts/build-app.sh`.
- **The wire types match Tinker v0.43.0.** One module, `postlab/types.py`, is shared by
  the engine and the SDK. Golden JSON fixtures under `spec/fixtures/` define the contract
  for Python and Swift.
- **The progress protocol (JSON lines on stdout) is the only link** between Python and
  Swift. It has one fixture file, `spec/fixtures/progress.jsonl`, tested on both sides.
- **Dev mode (`POSTLAB_DEV_PYTHON_PROJECT`) comes first.** The packaged runtime (bundled
  `uv`, then a managed Python env) comes later. Python changes never need an app rebuild.

## Build strategy

The riskiest unknowns go first: whether notarization works with a runtime downloaded
after install, and whether QLoRA training steps run on an 8GB Mac. Then comes a **thin
vertical slice**: a Self-test button → engine → SDK → recipe, 5 steps, loss chart on one
Mac. Everything else is filled in behind a path that already works. The single V1 gate
is the two-Mac test in the app (Task 24).

## Task list (details in `tasks/todo.md`)

### Phase 0: Kill the big risks
- [x] T1 Notarization spike: a notarized app runs `uv` → Python → `import mlx` on a fresh account
- [x] T2 MLX spike: QLoRA `forward_backward` / `optim_step` / adapter-off sampling on Qwen 0.5B 4-bit, 8GB Mac

### Checkpoint 0: go or no-go on the architecture (review with you)

### Phase 1: Thin slice, Self-test on one Mac (dev mode)
- [x] T3 Python scaffold, shared wire types, golden fixtures, `.gitignore`
- [x] T4 Engine core: auth, health, create session, `forward_backward`, `optim_step`
- [x] T5 SDK core: `ServiceClient`, `TrainingClient`, ordered `APIFuture`s
- [x] T6 `sl_basic` minimal: chat JSONL → masked `Datum`s → loop → progress events, plus the pirate dataset
- [x] T7 Swift package: `ProgressEvent` (contract test) and `ProcessRunner` (dev mode)
- [x] T8 Self-test window (dev mode) and `scripts/build-app.sh`

### Checkpoint A: clicking Self-test shows the loss going down on one Mac (review with you)

### Phase 2: Engine, SDK and recipe complete
- [x] T9 Checkpoints: `save_state`, `save_weights_for_sampler`, `from_state`, archive, `DELETE`, path safety, time-based cleanup
- [x] T10 Sampling: `/sample` with the adapter on or off, `SamplingClient`, stock-mlx-lm adapter parity
- [x] T11 Idempotency keys and SDK retries (fake proxy that drops connections)
- [x] T12 Engine guards: `/info`, memory check (507), model allowlist, limits, idle unload, bind addresses, `on_battery`
- [x] T13 Recipe loop: save-every, download, compare, auto-resume, prompt/completion format, `--close-at-end`
- [x] T14 Recipe helpers: `--validate-only`, `chat`, `close`
- [x] T15 SDK remaining surface and name-parity test against real `tinker`
- [x] T16 Slow end-to-end test: real model, 50 pirate steps, runtime recorded

### Checkpoint B: Self-test passes all three checks in dev mode, all tests green

### Phase 3: App shell complete
- [x] T17 Runtime setup: bundled `uv`, stamp, retry, logs. Keychain and key files
- [x] T18 Onboarding, mode switch, activation policy, Self-test checklist and report

### Checkpoint C: a dev-signed build on a fresh macOS user account goes onboarding → setup → Self-test and passes

✅ 2026-12-21 on the friend's M1 Pro with the notarized build: Self-test passed. Loose ends are in `docs/manual-test.md`.

### Phase 4: Host and Rent (tracks that can run in parallel)
- [x] T19 Host: toggle and engine lifecycle, Tailscale address, pairing code, new key, current job
- [x] T20 Host guardrails: keep-awake, battery watcher, lid notice, memory cap, Allow LAN (unplug check G3 open)
- [x] T21 Rent: hosts (pairing code, add or remove, status polling)
- [x] T22 Rent: new fine-tune form, check dataset, job view with live chart, cancel, jobs list
- [x] T23 Rent: Try it side-by-side chat and Finish

### Checkpoint D: the full Host ↔ Rent flow works on one Mac over localhost
- [x] Passed 2026-12-22

### Phase 5: Release and the V1 gate
- [x] T24 `scripts/release.sh` (full pipeline plus `--dry-run`), then the two-Mac V1 test from a notarized `.dmg`, with results recorded
- [x] T25 One window, no modes (0.2.0, `spec/SPEC-app-window.md`), after two-Mac run 1
- [x] T26 Code review of 0.2.0; fixes shipped as 0.2.1

### Checkpoint V1: every success criterion in the capability map is met
- [x] All but criterion 5 with 0.2.1: a network drop hung the job (`docs/v1-results.md`, run 2). Met with 0.4 (`docs/two-mac-0.4.md`)

## Parallelization

- Once T3 freezes the fixtures, **T7 (Swift)** can run alongside **T4–T6 (Python)**.
- In Phase 2, T9–T12 (engine) and T15 (SDK) touch separate files. T13 and T14 need T9
  and T10 first.
- In Phase 4, Host (T19, T20) and Rent (T21–T23) are independent tracks.

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Gatekeeper or hardened runtime blocks the Python env downloaded after install | ~~High~~ **Retired by T1** | Passed on the friend's fresh M1 Pro, notarized `.dmg`. See `spikes/notarize-uv/RESULTS.md` |
| QLoRA on 4-bit runs out of memory or is too slow on 8GB | ~~High~~ **Retired by T2** | Qwen 0.5B 4-bit, rank 32: 2.1 GB peak, 0.48 s per 4-example step. See `spikes/mlx-step/RESULTS.md` |
| Tinker-shaped gradient accumulation is wrong compared with mlx-lm | Med | Parity tests in T4 (accumulated == combined batch) and T10 (stock `mlx_lm.load` gives identical tokens) |
| The pirate check gives an unclear result at 50 steps | Med | T16 tunes steps and learning rate within the spec. The recorded result goes back into `SPEC-recipes.md` |
| A MacBook sleeps on lid close mid-job | Med | Host notice (T20), plus auto-resume from checkpoint (T13) |
| No Tailscale on the dev Mac yet | Low | Phases 0–4 use localhost only. Tailscale is needed only in T24 |

## What I need from you

1. **Before T1:** done. Notary profile `postlab-notary` is saved in the Keychain and named in
   the git-ignored `.env.release`. Fresh-install checks (T1, Checkpoint C, T23) run on the
   friend's Mac: the `.dmg` is sent over the internet or AirDrop so macOS quarantines it like
   a real download. It must be an Apple Silicon Mac that has never run PostLab.
2. **Before T24:** Tailscale installed on both Macs, and time with your friend for the
   two-Mac test.
