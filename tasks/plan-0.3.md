# Implementation plan: PostLab 0.3, network over iroh

Source spec: [SPEC-network](../spec/SPEC-network.md), approved 2026-12-22. Tasks: [todo-0.3.md](todo-0.3.md).
The V1 plan ([plan.md](plan.md)) still has T24 run 2 open, so it is left as it is.

## Overview

Replace Tailscale and LAN pairing with iroh, in today's Swift app. Python first, tested without the
app, then small Swift edits, then a release tested on two networks.

## Decisions

- **iroh in the engine's own process** (the spike ran it that way, and `/info` still answers mid-step).
- **Add first, delete last.** The old listening options stay until the Swift app stops using them
  (N8), so every task leaves a working app.
- **Everything goes through `127.0.0.1`**, so recipes, chat and close don't change.
- **The adapter download resumes** (N5). The spike showed why: see Risks.

## Order

```
N1 spike ─→ N2 codes ─→ N3 tunnel ─┬→ N4 engine ─┐
                                   ├→ N5 resume  ├→ A ─→ N7 app: codes, hosts ─→ N8 app: sharing ─→ N9 app: link ─→ B ─→ N10 cleanup ─→ N11 release ─→ gate
                                   └→ N6 link+SDK┘
```
N4, N5 and N6 touch separate files, so any order works. The Swift tasks are one after another.

## Risks

| Risk | Impact | What we do |
|---|---|---|
| iroh's Python package is unstable | ~~High~~ retired by N1 on one Mac | Pinned by hash. A Rust helper behind the same contract is the fallback |
| The two Macs can't connect directly | **High for the adapter download.** The public relay gives about 61 KB/s, so a rank 32 adapter (70 MB) takes about 20 minutes instead of 5 seconds. Training itself sends little | N5 resumes and shows progress; N9 says "Through a relay (slower)". If it happens on the friend's network, reconsider our own relay |
| A drop during a long download fails the job | High on slow links | N5. Today the 60 s retry budget counts from the start of the request |
| The macOS local network prompt confuses people, or is denied | Med | Tested in N9 on the real app, both answers |
| Strangers can dial a host's ID | Med | Key on every request, plus the limits in N3 |
| Two Macs on different networks behave unlike one Mac | High | First thing tested in N11, on a release candidate, before the full sheet |
