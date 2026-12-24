# Capability map: iroh and Tauri (0.3 and 0.4)

Status: **approved** 2026-12-22. It changes [capability-map.md](capability-map.md) decisions 4
(network), 8 (distribution) and 9 (platforms), and its `app-*` modules. Everything else there stands.
After each release ships, its outcome is folded into the original specs.

## Why

PostLab is heading for a pool of Mac, Windows and Linux machines that train together. Two V1
choices don't survive that: Tailscale or the same Wi-Fi as the way in, and a SwiftUI app.

- **iroh** dials a machine by its public key, wherever it is. No accounts, no IP addresses, and
  traffic is always encrypted.
- **Tauri** gives one app codebase for all three systems.

## Decided with the user, 2026-12-22

1. **Mac only for now, ready for more.** Same features as 0.2.1 plus what these specs list. Nothing
   Mac-only outside a few named files. Windows and Linux are the next project.
2. **iroh first (0.3, in today's Swift app), then Tauri (0.4).**
3. **iroh's free public relays** for now. The relay is a setting, so it can change without an app rewrite.
4. **The interface is redesigned**, from the user's three reference images: a dark
   drone-controller cockpit.
5. **A Basic / Advanced switch**, so newcomers and ML developers use the same app.

## Modules

| Module id | Responsibility | Depends on | Release |
|---|---|---|---|
| `network` | Reach a host by its iroh identity. Replaces Tailscale, LAN and IP-based pairing codes. Lives in the Python package, so the app, the SDK and later engine-to-engine training share it. | `engine`, `sdk` | 0.3 |
| `design` | The cockpit look, page layouts, and what Basic and Advanced show. | — | 0.4 |
| `desktop` | The Tauri app: a Rust core (port of `PostLabCore`) and a web interface. Replaces `app-shell`, `app-window`, `app-host` and `app-rent`, and their release steps. | `network`, `design` | 0.4 |

```
network ──ships 0.3──┐
design ──────────────┴→ desktop ──ships 0.4──→ delete the Swift app (done 2026-12-23)
```

Specs: [SPEC-network](SPEC-network.md) · [SPEC-design](SPEC-design.md) · [SPEC-desktop](SPEC-desktop.md)

**Why iroh goes in Python and not in Tauri's Rust side:** 0.3 can ship in the Swift app and 0.4
reuses it untouched; SDK users without the app get it; and distributed training needs it inside the
engine. iroh's Python package has everything this needs (checked in 2.0.0: persistent keys, custom
relays with tokens, two-way streams, path information).

## Unchanged in both releases

The engine's HTTP API and the progress protocol (apart from resumable downloads, SPEC-network), the
Tinker-shaped SDK names, the recipes, the managed
Python runtime, one job per host at a time, and MLX on Apple Silicon.

## Out of scope (deferred)

- Windows and Linux apps, as renter or host. MLX 0.33 publishes Windows and Linux wheels, so an MLX
  engine there looks possible, but it's untested.
- Distributed training across machines: needs its own design. 0.3 only makes hosts reachable.
- Marketplace, accounts, payments, host discovery.
- Our own relay, and auto-update.
