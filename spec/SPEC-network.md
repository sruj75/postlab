# Spec: network

Status: **approved** 2027-01-01 as one of the [four parts](SPEC-four-parts.md), built. Module id: `network` ([map](capability-map.md)). [Runs](SPEC-runs.md) uses it, and it calls the
[engines](SPEC-engine.md) on other Macs through the [tunnel](SPEC-tunnel.md).

The page "Network" in the app is about the people whose Macs these are: [SPEC-connections](SPEC-connections.md).

## Objective

Make many Macs look like one computer that never goes away. Network picks them, shares and splits the work, gets help, and moves a run when a Mac leaves. It doesn't know what Tinker is.

| What | Where it's specified |
|---|---|
| Which Macs, and who holds which layers | [SPEC-planner](SPEC-planner.md) |
| Several Macs that share each batch | [SPEC-shared-batches](SPEC-shared-batches.md) |
| A model over several Macs | [SPEC-split-model](SPEC-split-model.md) |
| Waiting, lending between runs, copies, and going on at another Mac | [SPEC-movable-runs](SPEC-movable-runs.md) |
| Answers written by many Macs | [SPEC-rl](SPEC-rl.md): Spreading the answers |

## What a run sees

One `Computer` for each run, in `network/computer.py`. It begins, learns from a batch, takes a step, writes answers, saves and ends.

- **Errors:** one gets out of it only if the script has to hear it: no Mac can do it, or somebody stopped it. "That Mac is gone" never does.
- **What the page has to know,** where it trains and why it waits, Network says as it happens. Runs writes it down.

## Only Network picks

The app says over stdin which Macs there are, each with its localhost address and what it says about itself, and says all of it again whenever something changes. It doesn't decide who does what. One thing is asked in
the app: whether a run may use the user's own Mac.

## How it's built

```
python/src/postlab/network/
  computer.py     → all the Macs of one run: what it asks for a step and for answers
  network.py      → which Macs there are, whose turn it is, and finding some for a run
  pick.py         → the rules: which Mac can do it, and where the run is over first
  speeds.py       → how fast each Mac and its links really were
  plan.py         → who holds which layers. One function without a network
  ways.py         → which Macs a group goes through, and how long a step takes that way
  sharing.py      → plans again after every step, and how good the estimates were
  team.py         → the Macs that do one step together
  batches.py      → a batch, cut into groups and put together again
  helping.py      → a Mac that helps a run, and the search for one
  answers.py      → hands out the answers, and writes again what's late
  moving.py       → copies, moving a run, and its saved states' way here
  keep.py         → a run's copy and the calls since, in its folder
  state_files.py  → a saved state in parts, and one adapter from them
  place.py        → one engine on some Mac: calls, retries, downloads
```

It uses nothing of Runs or the Gateway, and `test_borders.py` checks it.

## Testing

- Real engines on one computer, with a tiny model: 1 to 8 of them, slowed down, joining late, and stopped at every kind of call. The weights and losses are the same as on one.
- `scripts/cloud/ask.sh` does the same with three PostLabs, on one Mac or with two of GitHub's ([cloud-macs.md](../docs/cloud-macs.md)).
- The criteria are in the specs above: each belongs to what it's about.

## Boundaries

- **Always:** let a Mac decide what it gives; say on the run's page which Macs work and why.
- **Never:** change the maths that the script asked for; take a Mac that somebody's run waits for; send one Mac's data to another except to move that run, or for Macs that work on it together.
