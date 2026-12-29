# 0.6: training from code on real Macs

What this Mac can't show by itself. **Yours** = the Mac you write code on. **Friends'** = every Mac that shares, on another network than yours.
Not started: it needs a build, which hasn't been made.

## Before you start

1. **All Macs:** the 0.6 build. **Friends':** plugged in, lid open, **Share this Mac** on.
2. **Yours:** install PostLab for your Python with the command from **Start**. Put some data in `my-chats.jsonl` ([format](training-from-code.md)).

## Steps

**A recipe**

1. Copy the Chat recipe from **Start**, save it as `train.py`, run `python train.py`. It's in the app within 2 seconds, and the terminal is free again.
2. Turn Advanced on. **Note** what "Where the time went" says is the biggest part, and whether the Mac is **Direct** or **Through a relay**.
3. Around step 10, turn your Wi-Fi off for 30 seconds. The curve goes on by itself, without a gap.
4. Close your Mac's lid for 3 minutes, then open it. The run carries on by itself.
5. Restart your Mac while it trains. Open PostLab, open the run, press **Continue**. It carries on from its last saved state.
6. At the end: **Try it**, then **Save adapter…**.

**Your own script**

7. `postlab start my_script.py` with a script that says `import tinker`. **Note** which one, and anything it asked for that PostLab refused.
8. Press **Stop** during a run. The script ends with an error that says it was stopped in PostLab.

**More than one friend**

9. With two or more friends' Macs free, start a run and see which one it takes. Unplug that Mac. **Note** what your page says.
10. Train `Qwen/Qwen3-8B` on a Mac with 16 GB.

## Results

None yet.
