# Tasks: 0.4 (plan: [plan-0.4.md](plan-0.4.md))

## Phase 0: Risks

### D1: A signed Tauri shell
- [x] Window and menu bar item; closing the window keeps it running; quitting leaves no Python
- [x] Signed as the release is (hardened runtime, `uv` in `Contents/Helpers`), it starts PostLab's Python
- [x] It reads Keychain items made by the Swift app, without a prompt
- [x] Memory with the page idle is under 300 MB

## Phase 1: The core (`desktop/crates/core`, no Tauri)

### D2: Processes and secrets
- [x] ProcessRunner, key files, launcher, paths, logs; ProcessRunner, Secrets and PythonLauncher tests ported
### D3: Formats
- [x] Pairing codes, progress events, engine events, pirate rule, error texts: the shared fixtures pass
### D4: Hosts and the link
- [x] RentHosts and Link tests ported, including hosts saved by 0.2.1 and 0.3
### D5: Jobs, Try it, Finish
- [x] RentJobs and TryIt tests ported
### D6: Sharing
- [x] Host, Power and Window tests ported; IOKit power and sleep
### D7: Setup, Self-test, carry over
- [x] RuntimeSetup, SelfTest and Checklist tests ported; settings and hosts read once from the old preferences

### Checkpoint C
- [x] Every Swift test is ported, or listed in `desktop/DROPPED-TESTS.md` with the reason
- [x] Pair, train (link killed mid-job), Try it, Finish over iroh, from Rust with no window
- [x] `cargo check` of the core passes for Windows and Linux

## Phase 2: The cockpit

### D8: Commands and state
- [x] Typed commands, state events, generated TypeScript types; keys never reach the page; strict content policy
### D9: Shell and Job page
- [x] Icon rail, Basic/Advanced, tokens and font; the live curve, dial, host card, result, Try it, Finish
### D10: New fine-tune, Jobs list, Hosts
- [x] From a paired host to a running sample job in 4 clicks or fewer in Basic
### D11: Share this Mac, Self-test, first launch and setup
- [x] Every state shown in words, in both modes
### D12: Menu bar, closing, quitting, one instance
- [x] As SPEC-app-window says

### Checkpoint D: the user sees it running
- [x] The whole flow by hand; accessibility check clean; HTML in a dataset or answer shows as text
  (2026-12-25. The flow and the HTML: in the VM, `tasks/vm-findings.md`. axe-core on every state in `states.ts`, in
  Basic and Advanced, at 1120 and 900 px: no problems. Text over the gradients, which it can't judge, is at least 5.2:1)

## Phase 3: Switch over

### D13: Build and release scripts
- [x] `build-app.sh` and `release.sh` build the Tauri app; Self-test passes on it; memory measured
- [x] Updating from 0.2.1 keeps jobs, settings and keys; old hosts say "Pair again"
### D14: The gate (with the friend)
- [ ] [two-mac-0.4.md](../docs/two-mac-0.4.md), from two networks. Run 2026-12-24: works, with criteria 1 and 4 open and 6 things to fix (listed there)
- [x] 0.4.1: those six fixed
- [ ] The short retest: moved to 0.5, [two-mac-0.5.md](../docs/two-mac-0.5.md#retest-what-041-left-open)
- [x] `app/` is deleted (2026-12-23, at the user's request, before the gate)
