# Tasks: the engine on PyTorch, Mac release

Plan: [plan-torch.md](plan-torch.md)

### P1: Engine cut-over
- [ ] Every fast Python test passes on PyTorch; no `mlx` import or dependency is left
- [ ] Accumulated gradients equal one combined batch; adapter-off sampling equals the base model
- [ ] A saved adapter loads in stock `peft` and gives the same tokens; so does resuming after a restart
### P2: The real model
- [ ] The slow tests pass on the 4-bit Qwen 0.5B
- [ ] 50 pirate steps end at a loss no worse than MLX's, in at most twice its step time
### P3: Metal kernels
- [ ] The kernels' exact commit is pinned, and they are fetched before a job needs them
- [ ] The macOS 15 fallback is measured: supported, or the minimum becomes macOS 26

### Checkpoint A
- [ ] SPEC-engine, SPEC-sdk and SPEC-recipes match the code

### P4: Desktop app
- [ ] Models, setup text, download size, version line and file names; Rust and UI tests pass
- [ ] A 0.4 host or app on the other side gets a message that says to update
### P5: Build
- [ ] `build-app.sh` builds it; a fresh install and the Self-test pass

### P6: The gate (with the friend)
- [ ] 7B in 4-bit trains on the 16 GB Mac
- [ ] A two-Mac job from the notarized app
