# Capability map: 0.5

Status: **approved** 2026-12-24. 0.5 is the PyTorch engine ([SPEC-torch](SPEC-torch.md)) plus two changes the
user asked for: no more pairing codes, and no more downloading the `.dmg` for every version.

| Module id | Responsibility | Depends on |
|---|---|---|
| `auto-update` | PostLab opens at login in the background, and replaces itself with new versions | `desktop` |
| `group` | Friends' Macs find each other; a job goes to one that's free | `network`, `desktop` |

Specs: [SPEC-auto-update](SPEC-auto-update.md) · [SPEC-group](SPEC-group.md)

Since 0.6 `group` is replaced by `connections` ([map](capability-map-0.6.md)).

## Order

```
PyTorch engine (done) → auto-update → group → 0.5.0 installed by hand → repository public → 0.5.1 arrives by itself
                                               └ 7B on the friend's Mac, two networks
```

- **`auto-update` first:** sharing that survives a restart is part of it, and `group` needs that.
- **Updates need the public repository,** so fixes found while testing 0.5.0 are still installed by hand.
- **0.4 isn't released on its own.** Its two-network test runs on 0.5. This changes SPEC-torch's decision 2
  ("After 0.4"). The rule that PyTorch merges only after 7B trains on the 16 GB Mac stays.

## Out of scope

Choosing by distance or speed, queues, moving a running job to another Mac, one job on several Macs, Discord
sign-in, more than one network of Macs, Windows and Linux.
