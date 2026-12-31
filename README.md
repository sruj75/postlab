# PostLab

LoRA fine-tuning on your friends' Macs. You start a Python script on your own Mac: PostLab finds idle Macs among those of your connections, trains there, shows the run live in its app, and brings the
adapter back. Begin with [chat.py](examples/chat.py), which learns from a file of chats, or [maths.py](examples/maths.py), which learns from right answers: see
[training from code](docs/training-from-code.md). Scripts written for the `tinker` SDK run unchanged.
Two people connect once: one sends a link, the other presses it. From then on each can use the other's idle Macs, and sees at once who's online. Nobody else can.
There's no server of ours in between: the Macs talk to each other directly.

Something doesn't work? [Look here](docs/help.md).

**Status:** what's here is 0.7, which isn't released yet. [0.5.0](https://github.com/sruj75/postlab/releases/latest) is, and it's older than this page: no connecting by link and no training from
Python. What's [open](tasks/todo.md), and what real Macs [still have to show](docs/two-mac.md).

## What's here

| Folder | What it is |
|---|---|
| `python/` | The engine that trains on the host (PyTorch), the gateway that scripts talk to, the `postlab` command, and the network link (iroh) |
| `examples/` | Two whole scripts to begin with. The app shows them, and coding agents get them |
| `desktop/` | The macOS app (Tauri): `crates/core` holds all the logic, `src-tauri` the window and menus, `ui` the pages (React) |
| `page/` | The page behind an invitation: it opens PostLab, or offers the download. One file that contacts nothing |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` |
| `spec/` | What each part does and why. Start with the [map](spec/capability-map.md) |
| `tasks/` | [What's open](tasks/todo.md) |
| `docs/` | [Training from code](docs/training-from-code.md), [what to do if something goes wrong](docs/help.md), [models](docs/models.md) with their results, and the tests on real Macs |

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
and they're only told that it isn't available. Whoever gets your invite link can
connect with you, so send it only where you know the people. You choose for how long it works and for how many, and can cancel it or disconnect anybody at any time. The owner of a Mac that works on your run
could read your examples: they're never saved there, but it has to open them to train. The Macs talk over an encrypted
[iroh](https://www.iroh.computer) connection, directly when they can and otherwise through iroh's public relays, which
can't read it. The host accepts data and settings, never code.

## Licence

[Apache 2.0](LICENSE). What others wrote is inside the app too, and keeps its own licence: **Help > Licences**, or `python3 scripts/licences.py`.
