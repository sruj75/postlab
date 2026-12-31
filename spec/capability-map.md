# Capability map

**Goal:** training like on Tinker, on the Macs of people who know each other. You write the training script. PostLab finds the Macs, divides the work, carries on when one
leaves, and shows the run live. PostLab is the network behind your script and the dashboard in front of it.

One map for all versions. What each release added is in git, and in the date on each spec.

## Decisions that hold

1. **You train with your own script,** against Tinker's training interface. Two are there to begin with: [chat.py](../examples/chat.py) and [maths.py](../examples/maths.py).
2. **Not serving.** Asking and chatting with a saved model stay, because they test a checkpoint. Public inference is off until training is finished.
3. **PostLab may change where and when the work runs, never the maths the script asked for.** Two exceptions, and the app says so: rounding between different chips, and the loss
   `stable_reinforce`, whose whole formula Tinker hasn't published, so we use an open version and name it.
4. **A number is Tinker's or it's refused.** What we can't do gives an error with the reason, never a guess ([the table](../docs/tinker-parity.md)).
5. **Nobody's code runs on a friend's Mac.** Only data and settings go there. Your script, your files, and any function that scores answers stay on your Mac.
6. **No server of ours.** Macs talk to each other over iroh, directly or through its public relays. Whoever lends could read the examples; PostLab never writes them to a file there.
7. **One engine for every machine:** PyTorch, with 4-bit models and LoRA. Mac first; Windows and Linux are the next project.
8. **Python is installed by the app** on first launch, with a signed `uv` that ships inside it.
9. **Outside the App Store:** Developer ID, hardened runtime, notarized. The App Sandbox would block starting Python. macOS 15 or later, Apple Silicon.
10. **No outside brand in the product** (app, commands, package, messages, what coding agents are taught). Exceptions: licence notices, and names people need to find their things, such as models and
    Hugging Face. These specs do name others, to say exactly what we're compatible with.
11. **Others' code keeps its licence notice,** and code without a licence is never copied.

## Modules

| Module | Responsibility | Spec |
|---|---|---|
| `engine` | Trains and samples on the Mac that lends | [SPEC-engine](SPEC-engine.md) |
| `gateway` | Scripts written for the Tinker SDK train through it, and the app shows them live | [SPEC-gateway](SPEC-gateway.md) |
| `parity` | The rest of the Tinker SDK, and the table of what works | [SPEC-parity](SPEC-parity.md) |
| `rl` | Tinker's RL, with answers written by many Macs | [SPEC-rl](SPEC-rl.md) |
| `models` | Which models can be trained, under Tinker's own names | [SPEC-models](SPEC-models.md) |
| `planner` | For each Mac, which layers it holds: none, some or all. One choice for size and speed, by what's free now | [SPEC-planner](SPEC-planner.md) |
| `movable-runs` | Several runs at once; a run goes on elsewhere when its Mac leaves | [SPEC-movable-runs](SPEC-movable-runs.md) |
| `shared-batches` | One run made faster by Macs that share each batch | [SPEC-shared-batches](SPEC-shared-batches.md) |
| `split-model` | One model over several Macs, each with some of the layers | [SPEC-split-model](SPEC-split-model.md) |
| `network` | The encrypted way from Mac to Mac | [SPEC-network](SPEC-network.md) |
| `connections` | People connect by a link, use each other's idle Macs, and see at once who's online | [SPEC-connections](SPEC-connections.md) |
| `desktop` | How the app is built: a Rust core and a web interface | [SPEC-desktop](SPEC-desktop.md) |
| `app-shell`, `app-window`, `app-host`, `app-rent` | What the app does: setup and self-test, the window, lending this Mac, your jobs | [shell](SPEC-app-shell.md) · [window](SPEC-app-window.md) · [host](SPEC-app-host.md) · [rent](SPEC-app-rent.md) |
| `dashboard`, `design` | The run's page as live telemetry, and the look | [SPEC-dashboard](SPEC-dashboard.md) · [SPEC-design](SPEC-design.md) |
| `progress` | The lines a run writes and the app reads; the self-test, Try it and Finish | [SPEC-progress](SPEC-progress.md) |
| `sdk` | Our older client, inside: for the self-test, Try it and Finish | [SPEC-sdk](SPEC-sdk.md) |
| `release`, `auto-update` | A signed build, and Macs that update by themselves | [SPEC-release](SPEC-release.md) · [SPEC-auto-update](SPEC-auto-update.md) |

## Many Macs, always

A person has up to 50 connections, each with one or more Macs, all different, coming and going. Nothing may be designed for two. There are four ways to use many, and people
never choose between them:

| Way | What each Mac does | Module |
|---|---|---|
| Many runs | One run each | `movable-runs` |
| Writing answers for RL | Some of the answers | `rl` |
| Sharing batches | Some of the examples of every step | `shared-batches` |
| Splitting the model | Some of the layers | `split-model` |

**How PostLab divides them,** again whenever a Mac comes, goes or gets idle:
1. A run gets the Macs with which it ends soonest: often one, or several that share the batches, split the model, or both.
2. Runs that wait come before speeding up runs that already go.
3. Macs left over go where measured speeds say they save the most time. One that wouldn't help enough stays free.
4. They're given back as soon as somebody's run needs them, or their owner is back.

Each person's PostLab decides this for their own runs, among their own connections' Macs, and each Mac decides whose turn it is on it. There's no central planner that can fail.

**Large data goes from Mac to Mac,** never all through one, so more Macs don't make the user's own connection the limit.

**Tested with many:** every module that uses several Macs has a test with 8 engines on one computer, of different speeds, coming and going.

## Not specified yet

Each gets its spec before it's built: `shared-models` (several runs on one loaded model), `full-training` (all weights, for small models), `standing` (who lends more goes first).
Windows and Linux: host facts, power and keep-awake for each system; NVIDIA first, then AMD.

## Not planned

Running people's code on friends' Macs, payments, a marketplace, accounts, the App Store, iPhone and iPad.
