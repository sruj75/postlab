# PostLab

LoRA fine-tuning on a friend's Mac. One person shares an idle Apple Silicon Mac, another presses Train in the
PostLab app: it finds a free Mac among those of their connections, trains there, and brings the adapter back. Or train from Python, with a proven recipe or a loop
of your own, and watch it live in the app: see [training from code](docs/training-from-code.md). Scripts written for the `tinker` SDK run unchanged.
Two people connect once: one sends a link, the other presses it. From then on each can use the other's idle Macs, and sees at once who's online. Nobody else can.
There's no server of ours in between: the Macs talk to each other directly.
Training from Python and connecting by link are new in 0.6, which isn't released yet.

**Status:** 0.5.0 is [released](https://github.com/sruj75/postlab/releases/latest). New in it: the PyTorch engine, Macs that find each other, and updates by
themselves. With 0.4, jobs between two Macs worked, also on different networks, and carried on after a network drop
([results](docs/two-mac-0.4.md)). What 0.5 still has to show on two Macs is in [this list](docs/two-mac-0.5.md).

## What's here

| Folder | What it is |
|---|---|
| `python/` | The engine that trains on the host (PyTorch), the gateway that scripts talk to, the recipes, the `postlab` command, and the network link (iroh) |
| `desktop/` | The macOS app (Tauri): `crates/core` holds all the logic, `src-tauri` the window and menus, `ui` the pages (React) |
| `page/` | The page behind an invitation: it opens PostLab, or offers the download. One file that contacts nothing |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` |
| `spec/` | What each part does and why. Start with `capability-map.md`; each release has one of its own, the newest is `capability-map-0.6.md` |
| `tasks/` | The plans and the task lists |
| `docs/` | [Training from code](docs/training-from-code.md), [recipes](docs/recipes.md) and [models](docs/models.md) with their results, and the tests on real Macs |

## Develop

Needs an Apple Silicon Mac with macOS 15 or later, Xcode's command line tools, Rust 1.95 or later, Node and
[uv](https://docs.astral.sh/uv/).

```sh
npm --prefix desktop ci
npm --prefix desktop run build                               # the pages; the Rust build needs them

(cd python && uv run --all-extras pytest tests -q)           # Python tests
(cd desktop && cargo test --workspace)                       # Rust tests
npm --prefix desktop test                                    # interface tests
(cd page && npm ci && npm test)                              # the page behind an invitation

POSTLAB_DEV_PYTHON_PROJECT="$PWD/python" npm --prefix desktop run tauri dev   # run it on this checkout's Python
```

`scripts/release.sh` makes the `.dmg`. It needs a Developer ID certificate and a notary profile
(`spec/SPEC-release.md`).

## Security

Scripts on your Mac reach PostLab with a key that only your user can read. A shared Mac only lets in the Macs of people its owner is connected with, one run at a time;
anyone else is turned away before their first request. They get it only while you're away: 5 minutes without a touch, no call and nothing that fills the screen. Once you're back, it's yours again within 10 seconds,
and they're only told that it isn't available. Whoever presses a link first is
connected, so send it only to the person it's for: it works once, for 7 days, and you can disconnect anybody at any time. The owner of a Mac that works on your run
could read your examples: they're never saved there, but it has to open them to train. The Macs talk over an encrypted
[iroh](https://www.iroh.computer) connection, directly when they can and otherwise through iroh's public relays, which
can't read it. The host accepts data and settings, never code.
