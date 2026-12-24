# Tasks: the engine on PyTorch, Mac release

Plan: [plan-torch.md](plan-torch.md)

### P1: Engine cut-over
- [x] Every fast Python test passes on PyTorch; no `mlx` import or dependency is left
- [x] Accumulated gradients equal one combined batch; adapter-off sampling equals the base model
- [x] A saved adapter loads in stock `peft` and gives the same tokens; so does resuming after a restart
### P2: The real model
- [x] The slow tests pass on the 4-bit Qwen 0.5B
- [x] 50 pirate steps end at a loss no worse than MLX's, in at most twice its step time (0.83 against 1.02, 45 s
  against 42 s)
### P3: Metal kernels
- [x] The kernels' exact commit is pinned, and they are fetched before a job needs them
- [x] The macOS 15 fallback is measured, simulated on macOS 26: same results, up to 1.6 times slower
- [x] A job on macOS 15: the Self-test, in a VM with the real GPU (2026-12-25, [vm-findings.md](vm-findings.md)). It found the overflow that broke jobs

### Checkpoint A
- [x] SPEC-engine, SPEC-sdk and SPEC-recipes match the code

### P4: Desktop app
- [x] Models, setup text, download size, version line and file names; Rust and UI tests pass
- [x] A 0.4 host or app on the other side gets a message that says to update
### P5: Build
- [x] A fresh, hash-checked install imports the engine; the Rust core pairs, trains and finishes against it
- [x] `build-app.sh` builds it, and the Self-test passes in the app (macOS 15 VM, 2026-12-25)

### P6: The gate (with the friend)
- [ ] 7B in 4-bit trains on the 16 GB Mac
- [ ] A two-Mac job from the notarized app (both: `docs/two-mac-0.5.md`)
