# Your Mac and two cloud Macs

What takes more than one Mac is tested with two clean ones of GitHub's, instead of asking friends ([macs.yml](../.github/workflows/macs.yml)). They're free, because the repository is public. **What one Mac can test
runs on your own**: the tests, the real engine, the recipes and the models.

```sh
git push origin HEAD:sruj75/cloud-macs    # two Macs, from scratch
scripts/cloud/ask.sh                      # yours asks, once they're there
```

**First** and **Second** lend. Each builds the app, installs it, and copies an invite link. **Your Mac asks,** with a PostLab without a window and with a name and key of its own, so the installed one and your
screen are left alone. (Quit the installed one first: scripts find only one PostLab on a Mac.) It's built from the commit that was pushed, so all three are the same version. Then:

1. Your Mac presses both links, and says whether each is reached directly or through a relay.
2. A short run trains on one of them.
3. A run learns from its own answers, and both write them.
4. A run with bigger steps: both train it, each a share.
5. Qwen 3 8B, which has room on neither: each holds some of its layers.
6. A longer run. The Mac it's on crashes after step 16, is opened again 45 seconds later, and leaves for good after step 28. The run goes on at the other one, by itself.
7. The same run again, undisturbed: both have the same losses.

The two are played by [people.sh](../scripts/cloud/people.sh), which does only what a person can: read the window, press its buttons, pull the plug. What each Mac saw is kept for a week, and `ask.sh` fetches it:
`story.txt` (what happened when), `window-story.txt` (every change in the window), a picture and the logs. Your Mac's name and addresses are never there.

**Macs can be scarce.** GitHub cancels a job that got no Mac within 15 minutes ("not acquired by Runner"). `ask.sh` then asks for both again, up to 8 times.

**A relay, only here:** two Macs that can't reach each other directly don't train one run together. Cloud Macs may never get a direct way, so theirs have `POSTLAB_THROUGH_RELAY=1`.

**What this doesn't show:** a lid, a cord, Wi-Fi, two homes' routers, models that need over 10 GB, and how it looks and feels: [two-mac-0.6.md](two-mac-0.6.md) is for those.
