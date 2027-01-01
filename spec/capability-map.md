# Capability map

**Goal:** training like on Tinker, on the Macs of people who know each other. You write the training script. PostLab finds the Macs, divides the work, carries on when one
leaves, and shows the run live. PostLab is the network behind your script and the dashboard in front of it.

Who it's for and where it goes later: the [vision](../docs/vision.md).

One map for all versions. What each release added is in git, and in the date on each spec.

## Decisions that hold

1. **You train with your own script,** against Tinker's training interface. We say **Tinker-compatible**: a training script written for Tinker runs here. Something is built
   because a script needs it to train, not because Tinker has it. Two scripts are there to begin with: [chat.py](../examples/chat.py) and [maths.py](../examples/maths.py).
2. **Not serving.** Asking a saved model stays, in the app and from a script, because it tests a checkpoint. Public inference is off until training is finished.
3. **PostLab may change where and when the work runs, never the maths the script asked for.** Two exceptions, and the app says so: rounding between different chips, and the loss
   `stable_reinforce`, whose whole formula Tinker hasn't published, so we use an open version and name it.
4. **A number is Tinker's or it's refused.** What we can't do gives an error with the reason, never a guess ([the table](../docs/tinker-compatible.md)).
5. **Nobody's code runs on a friend's Mac.** Only data and settings go there. Your script, your files, and any function that scores answers stay on your Mac.
6. **No server of ours.** Macs talk to each other over iroh, directly or through its public relays. Whoever lends could read the examples; PostLab never writes them to a file there.
7. **One engine for every machine:** PyTorch, with 4-bit models and LoRA. Mac first; Windows and Linux are the next project.
8. **Python is installed by the app** on first launch, with a signed `uv` that ships inside it.
9. **Outside the App Store:** Developer ID, hardened runtime, notarized. The App Sandbox would block starting Python. macOS 15 or later, Apple Silicon.
10. **No outside brand in the product** (app, commands, package, messages, what coding agents are taught). Exceptions: licence notices, the `tinker` package that
    scripts import, and names people need to find their things, such as models and Hugging Face. These specs do name others, to say exactly what we're compatible with.
11. **Others' code keeps its licence notice,** and code without a licence is never copied.

## Four parts

What a script asks for goes down through them, and the numbers come back up. Each only knows the one below it.

```
your script  →  Gateway  →  Runs  →  Network  →  Engine
                └──────── on your Mac ───────┘     └ on every Mac that lends
```

| Part | What it does | It doesn't know | Spec |
|---|---|---|---|
| **Gateway** | Takes the script's calls, as Tinker would | Which Macs there are | [SPEC-gateway](SPEC-gateway.md) |
| **Runs** | Keeps each run: where it is, what it saved, and the lines that the app shows | That there's more than one computer | [SPEC-runs](SPEC-runs.md) |
| **Network** | Makes many Macs look like one: which Macs a run gets, who does what, and what happens when one leaves | What Tinker is | [SPEC-network](SPEC-network.md) |
| **Engine** | Trains and writes answers on the Mac that lends | Who decided what it does, and why | [SPEC-engine](SPEC-engine.md) |

On your Mac they're one program, `python -m postlab.gateway`. Imports go one way only, and `test_borders.py` checks it.

What's around them:

| Module | What it does | Spec |
|---|---|---|
| `tunnel` | The encrypted way from Mac to Mac, and who's there | [SPEC-tunnel](SPEC-tunnel.md) |
| `connections` | People connect by a link and use each other's idle Macs | [SPEC-connections](SPEC-connections.md) |
| `models` | Which models can be trained, under Tinker's own names | [SPEC-models](SPEC-models.md) |
| `app` | What the app does and how it looks: setup, lending this Mac, your runs | [SPEC-app](SPEC-app.md) |
| `desktop` | How the app is built: a Rust core and a web interface | [SPEC-desktop](SPEC-desktop.md) |
| `release` | A signed build, and Macs that update by themselves | [SPEC-release](SPEC-release.md) |

## Many Macs, always

A person has any number of connections, each one Mac, all different, coming and going. Nothing may be designed for two. There are four ways to use many, and people
never choose between them:

| Way | What each Mac does |
|---|---|
| Many runs | One run each |
| Writing answers for RL | Some of the answers |
| Sharing batches | Some of the examples of every step |
| Splitting the model | Some of the layers |

**How PostLab divides them,** again whenever a Mac comes, goes or gets idle:
1. A run gets the Macs with which it ends soonest: often one, or several that share the batches, split the model, or both.
2. Runs that wait come before speeding up runs that already go.
3. Macs left over go where measured speeds say they save the most time. One that wouldn't help enough stays free.
4. They're given back as soon as somebody's run needs them, or their owner is back.

Each person's PostLab decides this for their own runs, among their own connections' Macs, and each Mac decides whose turn it is on it. There's no central planner that can fail.

**Large data goes from Mac to Mac,** never all through one, so more Macs don't make the user's own connection the limit.

**Tested with many:** each of the four ways has a test with 8 engines on one computer, of different speeds, coming and going.

## Not specified yet

Each gets its spec before it's built: `shared-models` (several runs on one loaded model), `full-training` (all weights, for small models), `standing` (who lends more goes first).
Windows and Linux: host facts, power and keep-awake for each system; NVIDIA first, then AMD.

## Not planned

Running people's code on friends' Macs, payments, a marketplace, accounts, the App Store, iPhone and iPad.
