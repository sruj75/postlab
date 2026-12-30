# Tasks: the modules after 0.6 (plan: [plan-0.7.md](plan-0.7.md))

## A: movable-runs
- [x] A1 The engine hands out a state (adapter and optimizer) and takes one in, in pieces, checked
- [x] A2 The gateway keeps a copy and every call since; a run whose Mac is gone goes on elsewhere with the same numbers
- [x] A3 Several runs at once; one that finds no free Mac waits and says why
- [x] A4 Saved states are on the user's Mac, and a script goes on from them anywhere
- [x] A5 Which Mac: the fastest by its own measured speed; whoever used a Mac least goes first there
- [x] A6 The app: several runs, waiting ones with the reason, where a run moved
- [ ] A7 20 runs on 8 engines that come and go; three cloud Macs, one of which leaves for good

## B: rl
- [x] B1 The losses, against their published formulas
- [x] B2 Many answers at once, and the probabilities Tinker offers
- [x] B3 A session that only writes, and answers spread over every idle Mac
- [x] B4 What a script can do: the calls, `postlab.log`
- [x] B5 An RL recipe, and the pages
- [ ] B6 GSM8K on the real 0.6B; three cloud Macs

## C: a team of Macs
- [x] C1 A session for some of the layers: the same gradients as the whole
- [x] C2 Several Macs with one model: groups handed out, gradients added in a ring, one step for all
- [x] C3 Parts and copies at once, with a limit on unfinished groups; clipping and overflow decided for all
- [x] C4 The planner: fits, keeps the batch, then the fastest; times a few groups first; says when more Macs would not help
- [x] C5 Macs that talk directly, though their owners don't know each other (told by the run's owner, no pass)
- [x] C6 Leaving, joining, being slow
- [ ] C7 The pages; three cloud Macs; the try with real Macs

## D: parity
- [ ] D1 Saved states: list, label, copy, delete, expire, download, bring in
- [ ] D2 Several target words per position; losses sent as a calculation
- [ ] D3 Talking to a saved model over the two usual interfaces; the command line
- [ ] D4 Long examples; the table with a test for every line
