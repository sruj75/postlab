# Three people on cloud Macs

What takes more than one Mac is tested on three clean ones of GitHub's, instead of asking friends ([macs.yml](../.github/workflows/macs.yml)). They're free, because the repository is
public. **What one Mac can test runs on your own**: the tests, the real engine, the recipes and the models.

```sh
git push origin HEAD:sruj75/cloud-macs    # three Macs, from scratch
gh run watch                              # how it goes
```

**Asker** trains. **First** and **Second** lend. Each builds the app, installs it, and:

1. Asker copies two invite links. First presses theirs. Second presses First's, which was used and connects nobody, and then their own.
2. Asker sees two idle Macs, and whether they're reached directly or through a relay.
3. A short run trains on one of them.
4. A longer one trains, and the Mac it's on crashes after step 8. Its PostLab is opened again 45 seconds later, and the run carries on by itself.
5. After step 20 that Mac leaves for good. The run goes on at the other one, by itself.
6. The same run again, undisturbed, on the Mac that's left: both have the same losses.

They're played by [people.sh](../scripts/cloud/people.sh), which does only what a person can: read the window, press its buttons, open a link, type in a terminal, pull the plug.
Each Mac's `seen-…` is kept for a week: `story.txt` (what happened when), `window-story.txt` (every change in the window), pictures, the runs' files and the logs.

**Macs can be scarce.** GitHub cancels a job that got no Mac within 15 minutes ("not acquired by Runner"), and then the others stop too. `gh run rerun <run>` asks for all three again.

**What this doesn't show:** one run on several Macs at once, because that isn't built yet ([shared batches](../spec/SPEC-shared-batches.md), [split model](../spec/SPEC-split-model.md)).
Nor a lid, a cord, Wi-Fi, two homes' routers, models that need over 7 GB, and how it looks and feels: [two-mac-0.6.md](two-mac-0.6.md) is for those.
