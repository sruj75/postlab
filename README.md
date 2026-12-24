# PostLab

LoRA fine-tuning on a friend's Mac. One person shares an idle Apple Silicon Mac, another presses Train in the
PostLab app: it finds a free Mac by itself, trains there, and brings the adapter back. The Python SDK uses the same names as
[Tinker](https://thinkingmachines.ai/tinker/) (`forward_backward`, `optim_step`, `sample`, `save_state`).

**Status:** 0.5.0, not released yet. New in it: the PyTorch engine, Macs that find each other, and updates by
themselves. With 0.4, jobs between two Macs worked, also on different networks, and carried on after a network drop
([results](docs/two-mac-0.4.md)). What 0.5 still has to show on two Macs is in [this list](docs/two-mac-0.5.md).

## What's here

| Folder | What it is |
|---|---|
| `python/` | The engine that trains on the host (PyTorch), the SDK, the training job (`sl_basic`), and the network link (iroh) |
| `desktop/` | The macOS app (Tauri): `crates/core` holds all the logic, `src-tauri` the window and menus, `ui` the pages (React) |
| `service/` | The list of shared Macs, a small Cloudflare service. Jobs never pass through it |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` |
| `spec/` | What each part does and why. Start with `capability-map.md`, then `capability-map-0.3-0.4.md` and `capability-map-0.5.md` |
| `tasks/` | The plans and the task lists |
| `docs/` | Manual checks and the two-Mac test results |

## Develop

Needs an Apple Silicon Mac with macOS 15 or later, Xcode's command line tools, Rust 1.95 or later, Node and
[uv](https://docs.astral.sh/uv/).

```sh
npm --prefix desktop ci
npm --prefix desktop run build                               # the pages; the Rust build needs them

(cd python && uv run --all-extras pytest tests -q)           # Python tests
(cd desktop && cargo test --workspace)                       # Rust tests
npm --prefix desktop test                                    # interface tests
(cd service && npm ci && npm test)                           # the list's tests

POSTLAB_DEV_PYTHON_PROJECT="$PWD/python" npm --prefix desktop run tauri dev   # run it on this checkout's Python
```

`scripts/release.sh` makes the `.dmg`. It needs a Developer ID certificate and a notary profile
(`spec/SPEC-release.md`).

## Security

While a Mac is shared, everyone who uses PostLab can find it and send it a job, one at a time. A pairing code (for
Python scripts) contains the key to the host: send it only to people you trust. The two Macs talk over an encrypted
[iroh](https://www.iroh.computer) connection, directly when they can and otherwise through iroh's public relays, which
can't read it. The host accepts data and settings, never code.
