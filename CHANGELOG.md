# What's new

A few lines for people who use PostLab. `scripts/publish.sh` puts them on the release's page.

## 0.7.0

Not released yet.

- **Connect by link.** Send a link to a friend. Once they press it, you can use each other's Macs while they're idle. Nobody else can, and there's no server of ours in between. The public list of Macs is gone.
- **Train from Python.** Your script runs on your Mac and the work happens on your friends' Macs. Two whole scripts to begin with are on **Start**, and scripts written for the `tinker` SDK run unchanged.
- **Many Macs for one run.** PostLab shares the work when that's faster, and splits a model that's too big for one Mac.
- **Runs that go on.** When a Mac leaves, its run goes on at another one, with the same numbers.
- **Learning from its own answers.** You say what a good answer is, and every idle Mac helps to write them.
- **Each run live.** Its page shows the loss or your reward, which Mac does what, and where the time goes.
- **Ask a saved model** from any program that speaks one of the two usual chat interfaces.
- **When something goes wrong:** Help > Copy report, and [a page](https://github.com/sruj75/postlab/blob/main/docs/help.md) that goes by the sentence you see.
- PostLab is open source now, under Apache 2.0.

## 0.5.0

2026-12-24

- **PyTorch** trains the models now, on a Mac's graphics chip.
- **Macs find each other** by themselves. No more keys to send.
- **PostLab updates itself,** and opens when you log in.
