<p align="center">
  <img src="docs/images/banner.svg" alt="PostLab: fine-tune models on your friends' Macs. A script started on your Mac trains on five Macs. Some leave and come back, and its 40 steps go on." width="100%">
</p>

<p align="center">
  <a href="https://github.com/sruj75/postlab/actions/workflows/checks.yml"><img src="https://github.com/sruj75/postlab/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <a href="#tinker-compatible"><img src="https://img.shields.io/badge/Tinker-compatible-ffd84d?labelColor=1c1c1e" alt="Tinker-compatible"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-Apache_2.0-ffd84d?labelColor=1c1c1e" alt="Licence: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/macOS_15+-Apple_Silicon-ffd84d?labelColor=1c1c1e" alt="macOS 15 or later, Apple Silicon">
  <img src="https://img.shields.io/badge/Python-3.11+-ffd84d?labelColor=1c1c1e" alt="Python 3.11 or later">
</p>

<p align="center">
  <a href="#get-started">Get started</a> ·
  <a href="docs/training-from-code.md">Training from code</a> ·
  <a href="docs/models.md">Models</a> ·
  <a href="docs/help.md">Help</a> ·
  <a href="#contributing">Contributing</a>
</p>

**PostLab is an open-source, Tinker-compatible training stack that runs on your friends' Macs.** You write the training loop with the `tinker` SDK and start it on your own Mac. PostLab finds idle Macs among the people you're connected with, trains there, and brings the LoRA adapter back.

```python
import os

import tinker

client = tinker.ServiceClient(base_url=os.environ["TINKER_BASE_URL"])     # from postlab start
trainer = client.create_lora_training_client("Qwen/Qwen3-0.6B", rank=32).result()

for batch in batches:
    trainer.forward_backward(batch, "cross_entropy")                       # on your friends' Macs
    trainer.optim_step(tinker.AdamParams(learning_rate=1e-4)).result()

trainer.save_weights_for_sampler("mine").result()                          # back on yours
```

```sh
postlab start my_script.py     # the same script, no changes
```

It works on Macs with Apple Silicon today. **Windows and Linux are [next](spec/capability-map.md#not-specified-yet).**

> [!NOTE]
> This page describes 0.7, which isn't released yet. The [latest release](https://github.com/sruj75/postlab/releases/latest) is 0.5.0, which can't connect by link or train from Python. Until 0.7 is out, [run it from source](#develop).

## Watch it learn

<p align="center">
  <img src="docs/images/run.png" alt="A run's page in the PostLab app: the loss falling from 4.52 to 1.27, step 62 of 100, and three Macs that share the work" width="100%">
  <br><sub>The app, with sample data</sub>
</p>

- **Several Macs, one run.** PostLab shares out the work when that's faster, and splits a model that's too big for one Mac.
- **Macs come and go.** When one leaves, its run goes on at another.
- **Owners come first.** A Mac is lent only while nobody uses it, and is its owner's again within 10 seconds.

## Get started

1. **Open PostLab** on your Mac, and have a friend do the same.
2. **Connect once.** Send your invite link; your friend presses it. From then on each of you can use the other's idle Macs.
3. **Start a script.** Copy the install command from **Start** in the app, then:

```sh
postlab start chat.py my-chats.jsonl     # learns to answer like your examples
postlab start maths.py                   # learns from its own right answers
```

Both scripts are in [examples/](examples), and they're yours to change.

## What you can train

| To learn from | Use |
|---|---|
| Examples | [`chat.py`](examples/chat.py), with `cross_entropy` |
| Rewards | [`maths.py`](examples/maths.py), with `importance_sampling`, `ppo`, `cispo`, `dro` or `gspo` |
| Preferences (DPO) | `forward_backward_custom` |
| A teacher model | The teacher's likelihoods, as targets or as rewards |
| A loss of your own | `forward_backward_custom`: it's worked out on your Mac |

## Tinker-compatible

- **Scripts run as they are.** Six of the Tinker cookbook's own training scripts [run unchanged](docs/tinker-compatible.md#tinkers-cookbook): chat, maths, DPO, two kinds of distillation, and rubrics.
- **The numbers are right.** Next to the same training with transformers, PEFT and PyTorch, the loss per token is [never more than 0.004 apart](docs/tinker-compatible.md#the-same-numbers-as-without-postlab).
- **Nothing is left out quietly.** [Every call is listed](docs/tinker-compatible.md) with the test that shows it works. The few that can't work here say so.

PostLab is independent: it isn't made or endorsed by Thinking Machines Lab, who make Tinker.

## Models

Loss on examples the model never trained on, after 50 steps on an M2 MacBook with 8 GB:

| Model | Before | After | Memory |
|---|--:|--:|--:|
| Qwen 2.5 0.5B | 4.08 | **2.27** | 0.8 GB |
| Qwen 3 0.6B | 5.17 | **2.05** | 1.0 GB |
| Llama 3.2 1B | 4.72 | **1.89** | 1.6 GB |
| Qwen 2.5 1.5B | 3.60 | **1.97** | 1.3 GB |
| Qwen 3 1.7B | 7.13 | **1.62** | 1.4 GB |

Bigger ones, up to Qwen 3 32B, are there too, but [we haven't tested them yet](docs/models.md).

## Security

| What | Who gets it |
|---|---|
| **Your script and files** | Stay on your Mac. A friend's Mac gets data and settings, never code |
| **Your training examples** | Never saved on a friend's Mac, but its owner could read them while it trains |
| **Your Mac, when you share it** | Only people you're connected with, one run at a time, and only while you're away: 5 minutes without a touch, no call and nothing that fills the screen |
| **PostLab on your Mac** | Scripts reach it with a key that only your user can read |
| **The way between Macs** | Encrypted, over [iroh](https://www.iroh.computer): direct when possible, otherwise through public relays that can't read it. There's no server of ours |

Whoever gets your invite link can connect with you, so send it only to people you know. You choose how long it works and for how many, and can cancel it or disconnect anybody at any time.

Found a hole? [Tell us privately](SECURITY.md).

## Develop

You need an Apple Silicon Mac with macOS 15 or later, Xcode's command line tools, Rust 1.95 or later, Node and [uv](https://docs.astral.sh/uv/).

```sh
npm --prefix desktop ci
npm --prefix desktop run build               # the pages; the Rust build needs them
POSTLAB_DEV_PYTHON_PROJECT="$PWD/python" npm --prefix desktop run tauri dev
```

<details>
<summary><b>Run the tests</b></summary>

```sh
(cd python && uv run --all-extras pytest tests -q)           # Python
(cd desktop && cargo test --workspace)                       # Rust
npm --prefix desktop test                                    # interface
(cd page && npm ci && npm test)                              # the page behind an invitation
```

</details>

<details>
<summary><b>What's in each folder</b></summary>

| Folder | What it is |
|---|---|
| `python/` | The `postlab` command and the four parts behind it: the gateway that scripts talk to, the runs, the network that finds Macs and divides the work, and the engine that trains (PyTorch) |
| `examples/` | Two whole scripts to begin with |
| `desktop/` | The macOS app (Tauri): `crates/core` holds the logic, `src-tauri` the window and menus, `ui` the pages (React) |
| `page/` | The page behind an invitation. One file that contacts nothing |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` ([how](spec/SPEC-release.md)) |
| `spec/` | What each part does and why. Start with the [map](spec/capability-map.md) |
| `docs/`, `tasks/` | Guides, results, and what's open |

</details>

## Contributing

- **Something's broken?** Look in [Help](docs/help.md) first. Then open an issue with what **Help > Copy report** gives you.
- **Want to build something?** Start with the [map of the parts](spec/capability-map.md) and [what's open](tasks/todo.md). [CLAUDE.md](CLAUDE.md) has the tests and how we write, for people and coding agents.
- **Have a Mac with 16 GB or more?** Test [a bigger model](docs/models.md) on it and send us the result.

## Licence

[Apache 2.0](LICENSE). Other people's code inside the app keeps its own licence: see **Help > Licences**, or run `python3 scripts/licences.py`.
