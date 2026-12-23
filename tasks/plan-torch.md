# Plan: the engine on PyTorch, Mac release

Source spec: [SPEC-torch](../spec/SPEC-torch.md). Tasks: [todo-torch.md](todo-torch.md). Started 2026-12-24.

It lives on its own branch, `sruj75/torch-engine`, so 0.4 can still be fixed and released from
`sruj75/iroh-and-tauri-workspace` until its two-Mac test is done.

## Order, and why

```
P1 engine cut-over ─ P2 real model ─┬─ P3 Metal kernels ─┬─ P5 build, Self-test ─ P6 7B, two Macs
                                    └─ P4 desktop app ───┘
```

P1 is one commit: the session, sampling and checkpoints share the model object, so half of them on
PyTorch wouldn't run. The existing tests are the contract; they keep their cases and change only
where they touch framework objects or file names.

## Design decisions

- **Stock PEFT for LoRA**, no layers of our own: it wraps 4-bit layers, turns adapters off and defines
  the file format.
- **Gradients come from `torch.autograd.grad` into the session's buffer,** not `.backward()`. If a step
  runs out of memory halfway, the buffer still holds only whole calls, as with MLX.
- **The create request moves to its own file, `postlab.json`,** on the host. The downloaded archive stays
  exactly two files, and both are plain PEFT.
- **Sampling picks tokens on the CPU with its own seeded generator,** so it never touches the training
  state, and a seed gives the same choice from the same probabilities on any machine.
- **One small `device.py`** (pick the device, memory in use, free the cache): the only place that knows
  Mac from NVIDIA.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| 7B doesn't fit on 16 GB | High | The branch is merged only after P6 passes. Gradient checkpointing is the first thing to try |
| Metal kernels are native code fetched from the Hub by a movable version tag | High | P3 pins the exact commit |
| macOS 15 has no Metal kernels | Med | P3 measures the fallback |
| A 0.4 app meets a new host, or the reverse | Med | P4: a clear message, tested both ways |
