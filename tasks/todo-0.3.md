# PostLab 0.3: tasks

Definition of Done for each: `uv run --project python pytest python/tests -q` and
`swift test --package-path app` pass, the behavior was seen working, and the spec matches.

## Phase 1: Python

### N1: Spike, go or no-go
Throwaway code in `spikes/iroh-tunnel/`, results in its `RESULTS.md`.
- [x] A 50-step job through iroh, dialed by ID alone, gives the same loss as without it
- [x] Connection killed mid-step, and frozen for 35 s: the job carries on, each step applied once
- [x] Connect time, request time and speed measured, direct and through a relay
- Done 2026-12-22: **go** (`spikes/iroh-tunnel/RESULTS.md`). Found: public relays give 61 KB/s, so N5 was added
- Moved: two networks → N11, the local network prompt → N9 (both need the real app)

### N2: Pairing codes
`postlab://pair?n=…&k=…` in `net/code.py`, with `spec/fixtures/pairing_codes.json` shared with Swift.
- [x] Every good and bad code in the fixture gives the expected result, and a round trip is exact
- [x] A 0.2 code gives its own "older PostLab" error
**Verify:** `pytest python/tests/net/test_code.py`. **Deps:** none. **Files:** 3. **Size:** S

### N3: The tunnel
`net/endpoint.py`, `tunnel.py`, `accept.py`, `dial.py`. Adds `iroh==2.0.0`.
- [x] 0 B and 32 MB bodies, 8 requests at once, half-close: bytes arrive exactly
- [x] Connection killed: local sockets close at once, and the next request reconnects
- [x] Limits hold: 8 connections, 32 streams, a whole request header within 10 s; an unknown ALPN is refused
**Verify:** `pytest python/tests/net` with no internet. **Deps:** N2. **Files:** 5–6. **Size:** M

### N4: The engine over iroh
`--identity-file`, and the `network` event (endpoint ID, online, relay).
- [x] The same identity file gives the same endpoint ID after a restart
- [x] No internet: the engine still starts, says `online: false`, and recovers when it returns. (2026-12-25, in a macOS
  15 VM with its internet cut, [vm-findings.md](vm-findings.md); real Wi-Fi is still Retest 2 in [two-mac-0.5.md](../docs/two-mac-0.5.md))
- [x] Wrong or missing key through the tunnel gives `401`; keys and identities are never logged
**Verify:** `pytest python/tests/engine python/tests/net`. **Deps:** N3. **Files:** 3. **Size:** S

### N5: Adapter downloads that resume
Range requests on `GET /weights/archive`; the SDK continues from the last byte. New progress event
`download {done_bytes, total_bytes}`.
- [x] A download cut 3 times finishes with a matching SHA-256, without fetching anything twice
- [x] The 60 s budget starts again whenever bytes arrive; no bytes for 60 s still fails
- [x] The archive stays byte-identical between requests, or the download starts over
**Verify:** `pytest python/tests/sdk python/tests/recipes`. **Deps:** none. **Files:** 5. **Size:** M

### N6: The link helper and the SDK
`python -m postlab.link` (JSON lines), and `ServiceClient("postlab://pair?…")`.
- [x] Two hosts at once; `close` frees the port; asking for the same port again works
- [x] `path` events say direct, relay or none
- [x] The SDK and retry tests also pass through the tunnel
**Verify:** `pytest python/tests/net python/tests/sdk`. **Deps:** N3. **Files:** 4. **Size:** M

### Checkpoint A: the 50-step pirate test passes with the real engine, link and recipe over iroh
- [x] Passed 2026-12-22 (`pytest tests/e2e/test_pirate.py -m slow -k iroh`): found by ID over the
  internet, loss 4.62 → 1.01, pirate 0/5 base and 5/5 fine-tuned

## Phase 2: the Swift app

### N7: Codes and hosts
New `PairingCode`; hosts saved by endpoint ID with a name; jobs remember the endpoint ID.
- [x] Swift passes the same fixture as Python
- [x] A 0.2 host stays listed as "Pair again", and its key isn't lost
- [x] Hosts can be named and renamed; the typed address is gone
**Verify:** `swift test`. **Deps:** N2. **Files:** 5. **Size:** M

### N8: Sharing over iroh
Identity in the Keychain, passed as a key file. **Connect a friend** without the network picker.
- [x] The copied code works after a restart (Checkpoint B) and after changing networks; New key… ends it (both on two
  Macs, 2026-12-24, [two-mac-0.4.md](../docs/two-mac-0.4.md))
- [x] (All three seen in a macOS 15 VM, 2026-12-25; real Wi-Fi off: Retest 2) "Reachable from anywhere", "Connecting…" and "No internet connection" each show when true
- [x] `allowLAN`, `Network.swift`, `--bind-lan` and Tailscale detection are deleted
**Verify:** `swift test`, then by hand. **Deps:** N4, N7. **Files:** 6. **Size:** M

### N9: Renting over iroh
The app runs the link helper; status, jobs, Try it and Finish go through it.
- [x] The link killed mid-job: the app restarts it on the same port and the job carries on
- [x] Hosts shows Direct or Through a relay (slower); a job shows its download progress
- [x] The local network prompt: what it says, and that everything works when it's denied (2026-12-24, macOS 15 VM:
  Don't Allow and Allow both work, [vm-findings.md](vm-findings.md))
**Verify:** `swift test`, then by hand. **Deps:** N6, N7. **Files:** 6. **Size:** M

### Checkpoint B: this Mac paired with itself over iroh does the whole flow in the app
- [x] 2026-12-22, a check build: first-time setup, share, copy the code, pair (Direct), rename, a killed
  helper replaced, the code still good after a restart; only `127.0.0.1` listens; no processes after quit
- [x] 2026-12-22, on the charger: 100 steps (loss 4.62 to 0.17), the helper killed at step 25 and no step lost
  or repeated, adapter downloaded, Try it, Finish (data gone from the host), quit with nothing left
- [x] Pair, train, Try it, Finish; quitting leaves no Python processes; no TCP port open to the network

## Phase 3: Release

### N10: macOS 15, words and docs
- [x] Minimum is macOS 15 everywhere; no "Tailscale", "LAN" or `--bind-lan` left in code or app
- [x] SPEC-engine, -sdk, -recipes, -app-host, -app-rent and -app-window say what 0.3 does
- [x] The two-Mac sheet is rewritten for 0.3
**Verify:** `grep -rniE 'tailscale|bind-lan|allowLAN' app python scripts` is empty. **Deps:** N8, N9. **Size:** M

### N11: Release 0.3.0 and the two-network test (with the friend)
**Moved to 0.4 (D14)**, 2026-12-22: 0.3 isn't released on its own; its network code ships in the Tauri app.
- [x] First, from different networks: Direct or relay? Direct, 103 ms with the host on a hotspot (0.4.0, 2026-12-24)
- [ ] SPEC-network success criteria 1–6: 2 and 6 met, 5 on the host; 1, 3 (30 s) and 4 are in the 0.5 test
- [x] The checks left open in V1's run 2: network drop, Finish, unplug (0.4.0, 2026-12-24); the `.dmg` opened without
  a warning on the host, not noted on the renter
**Verify:** `scripts/release.sh`, then the sheet. **Deps:** N10. **Size:** M
