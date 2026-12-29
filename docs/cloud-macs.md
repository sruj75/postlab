# Testing on cloud Macs

Every push to `sruj75/cloud-macs` tests PostLab on clean Macs of GitHub's ([macs.yml](../.github/workflows/macs.yml)). They're free, because the repository is public. Up to five run at
once, each has 7 GB, and nothing is kept on them.

```sh
git push origin HEAD:sruj75/cloud-macs    # everything below
git push origin HEAD:sruj75/prove         # recipes, on real models (prove.yml)
gh run watch                              # how it goes
```

| Job | What it shows |
|---|---|
| Tests | Every fast test of Python, the app, its pages and the invite page |
| Real engine | One real model learns, fits, and works in plain `peft` ([models](models.md)). Three people; a recipe that loses its Mac, is killed and carried on; a job whose cord is pulled; a job over iroh |
| Two people | The real app on Macs of their own: it installs itself, one copies an invite link, the other presses it, a recipe trains, and a crash shows as **Offline**. Somebody who presses the used link is refused |

**Macs can be scarce.** GitHub cancels a job that got no Mac within 15 minutes ("not acquired by Runner"). `gh run rerun <run> --failed` asks again, for those only.

The people are played by [people.sh](../scripts/cloud/people.sh). It does only what a person can: read the window, press its buttons, open a link, type in a terminal. Pictures of the
windows, their words and the logs are kept with the run for a week, as `seen-…`.

**What cloud Macs can't show:** a lid, a cord, Wi-Fi, two homes' routers, models that need over 7 GB, and how it looks and feels. That's what [two-mac-0.6.md](two-mac-0.6.md) is for.
