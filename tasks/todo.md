# What's open

One list for all versions. What's done is in git. A task leaves this list when it's done and tested.

## On real Macs

Needs the friend's Mac and a 0.7 build. Every step is in [two-mac.md](../docs/two-mac.md).

- [ ] Between real homes: everyone connects by link, and a whole run on different networks (SPEC-connections 1–10, SPEC-gateway 1–6)
- [ ] The network gone for 30 seconds in the middle of a run: it carries on. Done between this Mac and a VM; open between two homes
- [ ] A real cord pulled out in the middle of a run, and plugged in again
- [ ] A lid closed and opened again: Offline within 2 s, back within 5 s of having internet
- [ ] This Mac asleep for some minutes in the middle of its own run
- [ ] The Mac that lends changes its network; sharing turned off
- [ ] 50 steps on one Wi-Fi, touching nothing: the time
- [ ] 7B or 8B in 4-bit on the friend's 16 GB Mac
- [ ] An update that arrives by itself, notarized, with no question from macOS

## On this Mac

- [ ] GSM8K with the real 0.6B, all of it. Takes this Mac for hours
- [ ] Qwen 3 4B: speed and memory per token, with everything else closed ([models](../docs/models.md))
- [ ] A live run watched in the real window
- [ ] The planner needs 0.7 s for 20 different Macs, and the gateway answers nobody meanwhile. Faster, or beside it
- [ ] A test hung once on GitHub (2026-12-31), most likely one of `test_each_setting_of_…`: a second run waited for a Mac that the
  first never lent, which happens when a script's process isn't found. That's fixed, but nobody saw it fail there. If a check says
  `STUCK`, what everybody waited for is below it
- [ ] `scripts/cloud/ask.sh here shares`, on a network where Macs find a direct way. On 2026-12-31 one of the two was only reached through
  the relay each time, so the run stayed on one Mac, and its page didn't say why. The code of a day earlier did the same
  On 2027-01-01 it failed 8 times of 8, before and after Network picks the Mac, once with no relay in sight when the run began: find out why
- [ ] The look of the start page and a run's page, once more with the user: "not really but its good for now" (2026-12-30)

## Needs a yes first

- [ ] Turn on GitHub Pages (Settings > Pages > Source: GitHub Actions), before any release. `publish.sh` then puts the invite page online itself
- [ ] Build and publish 0.7, with its date in `CHANGELOG.md`
- [ ] Delete the old list in Cloudflare (`postlab-list`). Nobody uses it

Decided for later: [backlog](../docs/backlog.md).
