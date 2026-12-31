# 0.6: training from code on real Macs

What this Mac can't show by itself. **Yours** = the Mac you write code on. **Friends'** = every Mac that shares, on another network than yours.
Not started. It needs a build of 0.6 and the page behind the links online (`page/`), and neither has been done. What a virtual Mac could show is done: losing the network,
freezing, quitting and crashing ([SPEC-connections](../spec/SPEC-connections.md#from-mac-to-mac)).

**What two of GitHub's Macs have shown already** ([cloud-macs.md](cloud-macs.md)), with this Mac asking: a link connects (1, without the page), a crash is **Offline** and the run moves
(20), a recipe and a script train (12, 18), both write answers, and both train one run. Those steps are here for what's different at people's homes: routers, lids, cords, and how it feels.

## Before you start

1. **Yours:** the 0.6 build, with **Share this Mac** on. **Friends':** plugged in, lid open, and at least one that never had PostLab. Everybody else has the 0.6 build.
2. **Yours:** install PostLab for your Python with the command from **Start**. Put some data in `my-chats.jsonl` ([format](training-from-code.md)).

## Steps

**Connecting**

1. Press **Copy invite link** once for every friend and send each their own. A friend with PostLab presses it, then **Open PostLab**, then **Connect**. **Note** how long it takes from
   **Connect** to being connected: at most 5 seconds. macOS says so on **Yours**.
2. The friend without PostLab presses theirs, downloads PostLab from that page and opens it. Nobody sends anything again. **Note** whether **Connect with …?** comes by itself, and which browser it was.
3. Quit PostLab on **Yours**, then a friend presses their link and **Connect**. You're **Offline** on their page. Open PostLab again: you're connected without doing anything.
4. Send a link that was used to somebody else. It connects nobody, and they're told.
5. Two friends who aren't connected with each other: neither sees the other or their Macs, and with a run of yours on one, the other doesn't see whose it is.
6. Add your second Mac with **Add another Mac…**. **Note** when every friend's page shows it: at most 5 seconds.
7. A friend closes their Mac's lid. **Note** how long until it's **Offline** for you: at most 2 seconds. They open it again: back at most 5 seconds after it has internet.
8. A friend turns their Wi-Fi off, then on. **Offline** within 5 seconds, back within 5.
9. A friend turns **Share this Mac** off: **Offline** for you at once, and it doesn't say why.
10. Disconnect from a friend during their run on your Mac. It stops within 5 seconds and says why. Connect again.
11. A week later, start a run. It must need nothing from anybody.

**A recipe**

12. Copy the Chat recipe from **Start**, save it as `train.py`, run `python train.py`. It's in the app within 2 seconds, and the terminal is free again.
13. Turn Advanced on. **Note** what "Where the time went" says is the biggest part, and whether the Mac is **Direct** or **Through a relay**.
14. Around step 10, turn your Wi-Fi off for 30 seconds. The curve goes on by itself, without a gap.
15. Close your Mac's lid for 3 minutes, then open it. The run carries on by itself.
16. Restart your Mac while it trains. Open PostLab, open the run, press **Continue**. It carries on from its last saved state.
17. At the end: **Try it**, then **Save adapter…**.

**Your own script**

18. `postlab start my_script.py` with a script that says `import tinker`. **Note** which one, and anything it asked for that PostLab refused.
19. Press **Stop** during a run. The script ends with an error that says it was stopped in PostLab.

**More than one friend**

20. With two or more friends' Macs free, start a run and see which one it takes. Unplug that Mac. **Note** what your page says.
21. Train `Qwen/Qwen3-8B` on a Mac with 16 GB.

## Results

None yet.
