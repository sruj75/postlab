# Tasks: the modules after 0.6 (plan: [plan-0.7.md](plan-0.7.md))

## A: movable-runs
- [x] A1 The engine hands out a state (adapter and optimizer) and takes one in, in pieces, checked
- [x] A2 The gateway keeps a copy and every call since; a run whose Mac is gone goes on elsewhere with the same numbers
- [x] A3 Several runs at once; one that finds no free Mac waits and says why
- [x] A4 Saved states are on the user's Mac, and a script goes on from them anywhere
- [x] A5 Which Mac: the fastest by its own measured speed; whoever used a Mac least goes first there
- [x] A6 The app: several runs, waiting ones with the reason, where a run moved
- [x] A7 20 runs on 8 engines that come and go; three Macs, one of which leaves for good (this one and two of GitHub's, 2026-12-31: crashed at step 16, left at 28, the same losses to the last digit)

## B: rl
- [x] B1 The losses, against their published formulas
- [x] B2 Many answers at once, and the probabilities Tinker offers
- [x] B3 A session that only writes, and answers spread over every idle Mac
- [x] B4 What a script can do: the calls, `postlab.log`
- [x] B5 An RL recipe, and the pages
- [ ] B6 GSM8K on the real 0.6B. Three Macs are done (2026-12-31). The trial takes this Mac for hours, and the plan without recipes gives it to a plain script, so it waits for that decision

## C: a team of Macs
- [x] C1 A session for some of the layers: the same gradients as the whole
- [x] C2 Several Macs with one model: groups handed out, gradients added in a ring, one step for all
- [x] C3 Parts and copies at once, with a limit on unfinished groups; clipping and overflow decided for all
- [x] C4 The planner: fits, keeps the batch, then the fastest; times a few groups first; says when more Macs would not help
- [x] C5 Macs that talk directly, though their owners don't know each other (told by the run's owner, no pass)
- [x] C6 Leaving, joining, being slow
- [x] C7 The pages; three Macs; the try with real Macs (two of GitHub's: 1.5 times as fast with the losses of one Mac, 2026-12-31; the real 8B in two parts, 12-30; the 1.7B in two parts, 12-31)

## D: parity
- [x] D1 Saved states: list, label, copy, delete, expire, download, bring in
- [x] D2 Several target words per position; losses sent as a calculation
- [x] D3 Talking to a saved model over the two usual interfaces; the command line
- [x] D4 Long examples; the table with a test for every line. Done the way https://github.com/modal-labs/spindle does it (the user, 2026-12-30), against https://github.com/thinking-machines-lab/tinker. Six of its recipes run unchanged; three reference runs are in `reference/` (2026-12-31)

## E: planner
- [x] E1 Small Macs hold a part of a model that would fit one bigger Mac, when that ends the run sooner
- [x] E2 What a Mac offers: memory that's free now, owner away or here; it stops within 10 seconds when the owner is back
- [x] E3 Several Macs taken at once: each holds itself for 20 seconds, and nobody waits forever
- [x] E4 Choosing by the earliest finish: measured speeds and links, what's on disk, the chance to stay, fair among lenders
- [x] E5 During a run: one Mac moves to other layers; the estimate is corrected by what happened
- [x] E6 Every kind of training on 1 and on 8 engines; the run's page says in one line why these Macs; free Macs get work while a faster one is busy
- [x] E7 The last try on cloud Macs, all six parts (2026-12-31). Each has passed on two of GitHub's Macs, not all in one run: `shares` needs a direct way between the two, which GitHub gives only sometimes. On this Mac all six pass in one go
