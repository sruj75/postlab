# Tasks: 0.5 (plan: [plan-0.5.md](plan-0.5.md))

## Phase 1: Updates by itself

### U1: Sharing is remembered
- [ ] On survives a restart, starts once setup is ready, and off stays off; tests in `core/tests`
- [ ] The first-launch page shows lending as a switch that's on; an updated Mac keeps its choice
### U2: Opens at login
- [ ] `--background`: menu bar only, no window, no Dock icon, the front app keeps the keyboard
- [ ] Turned on once after setup, only from an Applications folder; the switch on Share this Mac is obeyed for good
### U3: When to update
- [ ] A test for every row and everything "in the way" in SPEC-auto-update
### U4: The updater
- [ ] Checks at opening and hourly, downloads, installs, restarts; "Update ready" and **Update now** in the window
- [ ] Against a local server: none, newer, older, wrong signature, cut off, no answer
### U5: Setup retries after 1, 5, then every 15 minutes
- [ ] Tested with a step that fails and then works

### U6: Release files
- [ ] `release.sh` makes the signed archive and `latest.json`; `publish.sh` is separate and asks
### U7: An old signed build replaces itself with a new one
- [ ] Same Keychain items with no prompt, no Gatekeeper warning, sharing back on

## Phase 2: Finds Macs by itself

### G1: The list service, run locally
- [ ] PUT, GET, DELETE, expiry, token per Mac, limits, closed to new Macs; tests
### G2: Announce and list
- [ ] A shared Mac is on the list within a minute; listed Macs become hosts; New key is followed
### G3: Pick a Mac
- [ ] Each reason a Mac can't, most memory first, own Mac never, a refusal tries the next
### G4: Pages
- [ ] "Any free Mac"; codes and picking by hand only in Advanced; what others can see and do is said plainly
### G5: All together on this Mac
- [ ] Two engines, one local service: train, turn sharing off, see it go; the service down

## Phase 3: Out

### R1: 0.5.0
- [ ] Every suite passes; built; Self-test passes in the app
### R2: With the user
- [ ] The service is deployed to the user's Cloudflare account
- [ ] Update key made, second copy kept; build notarized
- [ ] 7B on the friend's 16 GB Mac; two networks ([two-mac-0.4.md](../docs/two-mac-0.4.md), rewritten)
- [ ] History searched for secrets, licence chosen, repository public, service closed to new Macs, 0.5.1 arrives by itself
