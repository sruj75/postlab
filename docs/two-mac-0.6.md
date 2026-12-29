# 0.6: training from code on real Macs

What this Mac can't show by itself. **Yours** = the Mac you write code on. **Friends'** = every Mac that shares, on another network than yours.
Not started: it needs the service (`service/`) deployed and a build with its address, which haven't been made.

## Before you start

1. **All Macs:** the 0.6 build. **Friends':** plugged in, lid open, **Share this Mac** on. After updating from 0.5 nobody is connected: that's step 1.
2. **Yours:** install PostLab for your Python with the command from **Start**. Put some data in `my-chats.jsonl` ([format](training-from-code.md)).

## Steps

**Connecting**

1. After the update, type your name on both sides. Send your link to every friend; each opens it and presses **Ask to connect**. macOS shows a notification on
   **Yours**. **Note** how long it takes from opening the link to being connected, at most a minute.
2. With one friend, compare the number over the phone before you accept.
3. Ask a friend whose Mac is off. Turn it on an hour later. They have the request without doing anything.
4. Two friends who aren't connected with each other: neither sees the other or their Macs, and with a run of yours on one, the other doesn't see whose it is.
5. Add your second Mac with **Add another Mac…**. **Note** when every friend's page shows it, at most 5 minutes.
6. Disconnect from a friend during their run on your Mac. It stops within 5 seconds and says why. Connect again.
7. A week later, start a run. It must need nothing from anybody.

**A recipe**

8. Copy the Chat recipe from **Start**, save it as `train.py`, run `python train.py`. It's in the app within 2 seconds, and the terminal is free again.
9. Turn Advanced on. **Note** what "Where the time went" says is the biggest part, and whether the Mac is **Direct** or **Through a relay**.
10. Around step 10, turn your Wi-Fi off for 30 seconds. The curve goes on by itself, without a gap.
11. Close your Mac's lid for 3 minutes, then open it. The run carries on by itself.
12. Restart your Mac while it trains. Open PostLab, open the run, press **Continue**. It carries on from its last saved state.
13. At the end: **Try it**, then **Save adapter…**.

**Your own script**

14. `postlab start my_script.py` with a script that says `import tinker`. **Note** which one, and anything it asked for that PostLab refused.
15. Press **Stop** during a run. The script ends with an error that says it was stopped in PostLab.

**More than one friend**

16. With two or more friends' Macs free, start a run and see which one it takes. Unplug that Mac. **Note** what your page says.
17. Train `Qwen/Qwen3-8B` on a Mac with 16 GB.

## Results

None yet.
