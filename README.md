# PostLab

LoRA fine-tuning on a friend's Mac. One person shares an idle Apple Silicon Mac, another sends it a
fine-tune job from the PostLab app, and gets the trained adapter back. The Python SDK uses the same names as
[Tinker](https://thinkingmachines.ai/tinker/) (`forward_backward`, `optim_step`, `sample`, `save_state`).

**Status:** 0.4.1. Jobs between two Macs work, also on different networks, and carry on after a network drop.
It's still being tested by two people: see [what's checked and what isn't](docs/two-mac-0.4.md).

## What's here

| Folder | What it is |
|---|---|
| `python/` | The engine that trains on the host (MLX), the SDK, the training job (`sl_basic`), and the network link (iroh) |
| `desktop/` | The macOS app (Tauri): `crates/core` holds all the logic, `src-tauri` the window and menus, `ui` the pages (React) |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` |
| `spec/` | What each part does and why. Start with `capability-map.md`, then `capability-map-0.3-0.4.md` |
| `tasks/` | The plans and the task lists |
| `docs/` | Manual checks and the two-Mac test results |

## Develop

Needs an Apple Silicon Mac with macOS 15 or later, Xcode's command line tools, Rust 1.95 or later, Node and
[uv](https://docs.astral.sh/uv/).

```sh
npm --prefix desktop ci
npm --prefix desktop run build                               # the pages; the Rust build needs them

(cd python && uv run pytest tests -q)                        # Python tests
cargo test --manifest-path desktop/Cargo.toml --workspace    # Rust tests
npm --prefix desktop test                                    # interface tests

POSTLAB_DEV_PYTHON_PROJECT="$PWD/python" npm --prefix desktop run tauri dev   # run it on this checkout's Python
```

`scripts/release.sh` makes the `.dmg`. It needs a Developer ID certificate and a notary profile
(`spec/SPEC-release.md`).

## Security

Only pair with people you trust: a pairing code contains the key to the host. The two Macs talk over an encrypted
[iroh](https://www.iroh.computer) connection, directly when they can and otherwise through iroh's public relays, which
can't read it. The host accepts data and settings, never code.
