# Your Mac and two cloud Macs

What takes more than one Mac is tested with two clean ones of GitHub's, instead of asking friends ([macs.yml](../.github/workflows/macs.yml)). They're free, because the repository is public. **What one Mac can test
runs on your own**: the tests, the real engine, the example scripts and the models.

```sh
scripts/cloud/ask.sh here                 # first all of it on your Mac, with tiny models: about 7 minutes
git push origin HEAD:sruj75/cloud-macs    # then two Macs, from scratch
scripts/cloud/ask.sh                      # yours asks, once they're there
```

**First** and **Second** lend. Each builds the app, installs it, and copies its invite link. **Your Mac asks,** with a PostLab without a window and with a name and key of its own, so the installed one and your
screen are left alone. (Quit the installed one first: scripts find only one PostLab on a Mac.) It's built from the commit that was pushed, so all three are the same version.

**Six parts, each on its own.** Every part opens a new PostLab of yours, which is somebody new, and presses the link of each of the two. One that fails says why, and the next one still runs. At the end you see which passed.

| Part | What happens |
|---|---|
| `connect` | Your Mac presses both links, and says whether each is reached directly or through a relay |
| `short_run` | A short run trains on one of them |
| `answers` | A run learns from its own answers, and both write them |
| `shares` | A run with bigger steps: both train it, each a share. Your Mac then trains the same alone, and the losses are the same |
| `split` | A model that has room on neither: each holds some of its layers. GitHub's Macs offer 2.1 GB each (**Memory for jobs: 30%**), so it's Qwen 3 1.7B there. On your Mac it's the 8B, then the 4B |
| `moves` | The same run twice. In the second, the Mac it's on crashes after step 16, is opened again 45 seconds later, and leaves after step 28. The run ends at the other one, by itself, with the same losses. On GitHub's Macs up to 3% apart: a second one may join either run at any step, and rounding differs then |

```sh
scripts/cloud/ask.sh here shares          # only that part, on your Mac
scripts/cloud/ask.sh RUN shares split     # only those, on the two that are still there
```

If a part fails, the two Macs stay, 2½ hours at most, so that it can be tried again. With `MINE=1` your side is what's in your folder now, and not what was pushed.

**On your Mac** the two are more PostLabs, with everything real but the model: [tiny.py](../desktop/crates/core/tests/two/tiny.py) puts a tiny one in place of each, with the real one's name, tokenizer and number of
layers, and lets it take its time as if each engine had a Mac of its own. PostLab still plans with the real one's size, so the 8B is split. This finds mistakes in how Macs work together, and in the test itself.
**It can't show** that the real 8B fits, trains and learns in parts, how fast real Macs are, or how a slow or indirect connection behaves.

The two are played by [people.sh](../scripts/cloud/people.sh), which does only what a person can: read the window, press its buttons, pull the plug. What each Mac saw is kept for a week, and `ask.sh` fetches it once all parts have passed:
`story.txt` (what happened when), `window-story.txt` (every change in the window), a picture and the logs. Your Mac's name and addresses are never there.

**Macs can be scarce.** GitHub cancels a job that got no Mac within 15 minutes ("not acquired by Runner"). `ask.sh` then asks for both again, up to 8 times.

**A relay, only here:** two Macs that can't reach each other directly don't train one run together. Cloud Macs may never get a direct way, so theirs have `POSTLAB_THROUGH_RELAY=1`. iroh's relay lets short bursts through and then about 90 KB a second.
Then a Mac that joins `shares` takes a minute or more to copy the weights, and the run stands still for so long, or PostLab says that a second Mac wouldn't help and `shares` fails: try it again
with a new pair. Which it was is in the engine's log (`mail …, was slow`).

**What this doesn't show:** a lid, a cord, Wi-Fi, two homes' routers, models that need over 10 GB, and how it looks and feels: [two-mac.md](two-mac.md) is for those.
