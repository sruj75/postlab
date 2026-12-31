# Tests on real Macs

What this Mac, a virtual one and [GitHub's Macs](cloud-macs.md) can't show by themselves: routers, lids, cords, and how it feels. **Yours** = the Mac you write code on. **Friends'** = every Mac that
shares, on another network than yours.

**Not started for 0.7.** It needs a build of 0.7 and the page behind the links online (`page/`), and neither has been done. What two of GitHub's Macs have shown already, with this Mac asking: a link
connects (1, without the page), a crash is **Offline** and the run moves (17), a script trains (12), both write answers, and both train one run.

## Before you start

1. **Yours:** the new build, with **Share this Mac** on. **Friends':** macOS 15 or later, plugged in, lid open, and at least one that never had PostLab. Everybody else has the same build.
2. Download the `.dmg` in a browser or send it by AirDrop. **Not from a WhatsApp chat:** macOS refuses to run apps from there.
3. **Yours:** install PostLab for your Python with the command from **Start**. Put some data in `my-chats.jsonl` ([format](training-from-code.md)).

macOS may ask whether PostLab can find devices on the local network. Either answer should work; note which you gave.

## Steps

**Connecting**

1. Press **Copy** beside your invite link once and send every friend the same link. A friend with PostLab presses it, then **Open PostLab**, then **Connect**. **Note** how long it takes from
   **Connect** to being connected: at most 5 seconds. macOS says so on **Yours**.
2. The friend without PostLab presses it too, downloads PostLab from that page and opens it. Nobody sends anything again. **Note** whether **Connect with …?** comes by itself, and which browser it was.
3. Quit PostLab on **Yours**, then a friend presses the link and **Connect**. You're **Offline** on their page. Open PostLab again: you're connected without doing anything.
4. Under **Invite people**, press **Change** and make a link for 1 person, and send it to two people. The second isn't connected, and is told. Disconnect the first, who presses it again: the same.
5. Two friends who aren't connected with each other: neither sees the other or their Macs, and with a run of yours on one, the other doesn't see whose it is.
6. Open a friend's link on your second Mac too. **Note** when it's on their page, as a Mac of its own: at most 5 seconds.
7. A friend closes their Mac's lid. **Note** how long until it's **Offline** for you: at most 2 seconds. They open it again: back at most 5 seconds after it has internet.
8. A friend turns their Wi-Fi off, then on. **Offline** within 5 seconds, back within 5. Then they switch to another network: the same.
9. A friend turns **Share this Mac** off: **Offline** for you at once, and it doesn't say why.
10. Disconnect from a friend during their run on your Mac. It stops within 5 seconds and says why. Connect again.
11. A week later, start a run. It must need nothing from anybody.

**Your script**

12. `postlab start chat.py` with the script from **Start**, and `postlab start` with one of your own that says `import tinker`. It's in the app within 2 seconds. **Note** anything PostLab refused.
13. On the run's page, **note** what "Where the time went" says is the biggest part, and whether the Mac is **Direct** or **Through a relay**.
14. Around step 10, turn your Wi-Fi off for 30 seconds. The curve goes on by itself, without a gap.
15. Close your Mac's lid for 3 minutes, then open it. The run carries on by itself.
16. Press **Stop** during a run. The script ends with an error that says it was stopped in PostLab.
17. With two or more friends' Macs free, start a run and see which one it takes. Pull that Mac's cord. **Note** what your page says, and where the run goes on. Plug it in again: "Ready".
18. At the end: **Try it**, **Save adapter…**, then **Finish**. The friend's `~/Library/Application Support/PostLab/host/sessions/` has nothing of that run.
19. Both on one Wi-Fi: 50 steps, touching nothing. **Note** the time.
20. Train `Qwen/Qwen3-8B` on a Mac with 16 GB.

**By itself**

21. A friend logs out and in. PostLab is in the menu bar, no window opened, and sharing is on.
22. Once a newer version is out: leave both Macs alone with the window closed. Within 75 minutes both have it, sharing is on, and macOS asked for nothing.

## Results

None yet for 0.7.

### Before it

Two Macs, this one and a friend's (M1 Pro, 16 GB). The whole reports are in git before 2026-12-31, as `v1-results.md`, `two-mac-0.4.md` and `two-mac-0.5.md`.

| When | Version | What it showed | What it found |
|---|---|---|---|
| 2026-12-22 | 0.1.0 | A whole job over one Wi-Fi: 50 steps in 71 s, loss 4.62 → 1.01, adapter back | A `.dmg` opened from WhatsApp is blocked by macOS |
| 2026-12-24 | 0.2.1 | 100 steps, Try it; an unplugged Mac stopped within 7 s | A network drop hung the job. Fixed since 0.4 |
| 2026-12-24 | 0.4.0 | Different networks, **Direct** both times; two 10 s drops survived; Finish left nothing there; no port open to the network | "Reachable" shown without a network, slow to see a Mac leave, an unplugged job lost. All fixed in 0.4.1 |
| 2026-12-24 and 25 | 0.5.0 | A clean macOS 15 in a virtual machine: installing, a 31 s drop, through a relay, a full disk, updating by itself | 10 mistakes, all fixed, each with a test |

0.5's own test on two Macs was never done. What of it still matters is in the steps above.
