# Tasks: 0.5 (plan: [plan-0.5.md](plan-0.5.md))

## Phase 1: Updates by itself

### U1: Sharing is remembered
- [x] On survives a restart, starts once setup is ready, and off stays off; tests in `core/tests`
- [x] The first-launch page shows lending as a switch that's on; an updated Mac keeps its choice
### U2: Opens at login
- [x] `--background`: menu bar only, no window, no Dock icon, the front app keeps the keyboard
- [x] Turned on once after setup, only from an Applications folder; the switch on Share this Mac is obeyed for good
- [x] A real login: restarted a macOS 15 VM, in the menu bar without a window, sharing on (2026-12-25, [vm-findings.md](vm-findings.md))
### U3: When to update
- [x] A test for every row and everything "in the way" in SPEC-auto-update
### U4: The updater
- [x] Checks at opening and hourly, downloads, installs, restarts; "Update ready" and **Update now** in the window
- [x] Against a local server: none, newer, older, wrong signature, cut off, no answer
### U5: Setup retries after 1, 5, then every 15 minutes
- [x] Tested with a step that fails and then works

### U6: Release files
- [x] `pack-update.sh` makes the signed archive and `latest.json`: used for U7's test
- [x] `release.sh` as a whole (2026-12-25)
- [x] `publish.sh`, which is separate and asks: 0.5.0 is out (2026-12-25), and downloads signed out as it was built
### U7: An old signed build replaces itself with a new one
- [x] Two signed debug builds, 2026-12-24: 0.5.1 → 0.5.2 in the background in 33 s, same Keychain items with no prompt,
  sharing back on and on the list, the front app stayed in front
- [ ] The same with notarized builds: no Gatekeeper warning

## Phase 2: Finds Macs by itself

### G1: The list service, run locally
- [x] PUT, GET, DELETE, expiry, token per Mac, limits, closed to new Macs; tests
### G2: Announce and list
- [x] A shared Mac is on the list within a minute; listed Macs become hosts; New key is followed
### G3: Pick a Mac
- [x] Each reason a Mac can't, most memory first, own Mac never, a refusal tries the next
### G4: Pages
- [x] "Any free Mac"; codes and picking by hand only in Advanced; what others can see and do is said plainly
### G5: All together on this Mac
- [x] Two engines, one local service: train, turn sharing off, see it go; the service down
  (2026-12-24, `tests/group_real.rs`: both hosts found in 20 s; two people pressed Train at once, one job moved to the
  other Mac, both finished; a new key and the service being down needed nothing from anyone)

### 0.4.1 brought in (2026-12-24)
- [x] Merged; a job waits for an unplugged host on PyTorch too, also when the cord goes while its model loads
- [x] The renter's page says when the host can't be reached; the host says when the job is done
- [x] Real 0.5B job over iroh, frozen for 35 s and "unplugged" at step 12: every loss the same as undisturbed
  (`tests/unplug_real.rs`)
- [ ] The same with a real cord and real Wi-Fi: the Retest in [two-mac-0.5.md](../docs/two-mac-0.5.md)

## Phase 3: Out

### R1: 0.5.0
- [x] Every suite passes (2026-12-24, after 0.4.1 came in)
- [x] Built; Self-test passes in the app (signed, not notarized; on macOS 15 in a VM, 2026-12-25, [vm-findings.md](vm-findings.md))
### R2: With the user
- [x] The service is deployed to the user's Cloudflare account, and its address is in `desktop/list.url`
  (2026-12-24; `tests/group_real.rs` passes against it: found in 26 s)
- [x] Update key made, public half in `desktop/update.pub`; it signs, and a wrong password is refused
- [x] A second copy of the key file on the T9 (2026-12-24; it signs and matches `desktop/update.pub`)
- [x] A second copy of the key's password, away from this Mac: not wanted (the user, 2026-12-25)
- [x] `.env.release` has the notary profile, and Apple accepts it (2026-12-24)
- [x] Build notarized (2026-12-25, `a49cee2`, 4 min: Apple accepted the app and the `.dmg`. On a clean macOS 15 VM with
  Gatekeeper on and no internet it opens after the usual "downloaded from the Internet" question)
### R3: Two Macs ([two-mac-0.5.md](../docs/two-mac-0.5.md)). The code is there; none of it is tried on two Macs
- [ ] Steps 1–7: they find each other, and a whole job on different networks, with a 30 s drop
- [ ] Step 8: 7B on the friend's 16 GB Mac
- [ ] Steps 9 and 11–13: the host changes networks, key, sharing and lid
- [ ] Retest 1–3: a real unplug, Wi-Fi off for 30 s, speed on one Wi-Fi
### R4: Public
- [x] History searched for secrets (none, 2026-12-25), repository public
- [ ] Service closed to new Macs, once the user's and the friend's Macs are on 0.5.0 (sooner would turn them away too)
- [ ] Licence chosen; 0.5.1 arrives by itself
