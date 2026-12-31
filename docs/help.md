# If something goes wrong

Look here for the sentence you see. If nothing here helps, [send a report](#send-a-report).

## No Mac takes my run

The run's page and your script say why, Mac by Mac: "No Mac could take this job. Apple M1 Pro, 16 GB: on battery." Most of these pass, and the run then starts by itself. Keep PostLab and the script open.

| It says | What it means |
|---|---|
| "No other Mac is online" | Every Mac you're connected with sleeps, has no internet, or has **Share this Mac** off |
| "not available right now" | Somebody is using it. It's free 5 minutes after they last touched it |
| "on battery", "battery low" | It has to be plugged in |
| "busy with a job", "has another run of yours" | One run at a time. The next one gets it |
| "still has your last job" | Open that job under **Jobs** and press **Finish** |
| "too little free memory right now" | Other apps there need the memory. Closing some helps |
| "not enough memory for this model" | This Mac never can. Try a [smaller model](models.md) |
| "has another version of PostLab" | Open PostLab on both Macs and leave it: it updates itself |
| "didn't let this Mac in" | You aren't connected with its owner any more. Ask for a new link |

If nobody can use *your* Mac, look at **Share this Mac**. "Paused: on battery" means it's waiting to be plugged in, "Ready once you're away" that you're using it.

## A link doesn't work

| It says | What to do |
|---|---|
| "This link isn't complete. Copy the whole link." | Copy it again. Some chat apps cut it off |
| "This invitation has ended" or "is full" | Ask for a new one |
| "That's your own link." | Send it to somebody else: they press it, not you |
| "You're connected with … already." | Nothing to do |
| "You're connected as soon as both Macs are on." | Leave PostLab open on both |

If pressing it opens nothing, PostLab isn't installed yet: the page behind the link has the download.

## A run waits, or moves

- **"Waiting for a Mac"**: see [above](#no-mac-takes-my-run).
- **"Can't reach … right now"**: that Mac was closed or lost its internet. If it isn't back in 2 minutes, the run goes on at another one, with the same numbers.
- **"Needs your Mac too"**: the model is too big for the others. Press **Use this Mac too**, or leave it waiting.
- **"Its script uses another run"**: normal, if your script has several runs.

Don't start the script again, or you have two runs. If the script itself ended, start it with the same command: `chat.py` and `maths.py` go on after the last saved state.

## A run stays on one Mac

It only gets more Macs when that makes it faster, and its page says why not:

- **"Each step is too small to be shared."** Use more examples per step.
- **"A second Mac wouldn't help …"** Passing the results on takes longer than the work itself. More examples per step help, and so does a faster connection: under **Network**, "Direct" is better than "Through a relay".
- **"The run is over before another Mac would be of use."** Nothing to do.

## A script can't find PostLab

| It says | What to do |
|---|---|
| `KeyError: 'TINKER_BASE_URL'` | Start the script with `postlab start my_script.py` instead of `python` |
| "PostLab isn't set up on this Mac yet" | Open the app once |
| "PostLab isn't answering at …" | Open the app, and leave it open |
| "No module named 'postlab'" or "'tinker'" | Copy the command from **Start** again, and run it for the same Python as your script |
| "PostLab doesn't support … yet" | [What doesn't work yet](training-from-code.md#what-doesnt-work-yet) |

## Setup fails

PostLab tries again by itself, and **Retry** does it at once. What's downloaded already stays.

- **"there's no internet connection, or it's too slow"**: it needs about 200 MB. Some company networks block it.
- **"this Mac's disk is full"**: free at least 2 GB.
- Anything else: **Show full log**, or send a report.

"This copy of PostLab is damaged": download it again and replace the old one. Your jobs and connections stay.

## The disk is full

Models take the most room. They're in `~/.cache/huggingface`, in `hub` and `postlab-parts`, a folder each; what you delete there is downloaded again when it's needed. Old jobs can go under **Jobs**, but save an adapter you want to keep first.

## A run stopped with an error

| It says | What to do |
|---|---|
| "The training's numbers got too large to compute with." | Try a lower learning rate, a tenth of what it was |
| "The host doesn't have enough memory for this model." | Try a smaller model, or shorter examples |
| "The Mac's graphics chip gave up" | Its memory was full. Close other apps there and start it again |
| "The host's owner stopped this job." | Start it again: another Mac takes it |

## Send a report

**Help > Copy report…** in the menu bar, or **Copy report…** where something failed. It has the version, how this Mac is doing, the run, and the last lines of PostLab's logs. Names, keys, links and your examples
are taken out. You see the whole text first, and PostLab sends it to nobody: paste it where you ask for help, for example in a [new issue](https://github.com/sruj75/postlab/issues/new). Everybody can read those.

If you found a way to get at somebody's Mac or data, please [tell us privately](https://github.com/sruj75/postlab/security/advisories/new) instead.

The logs themselves are in `~/Library/Logs/PostLab`. They stay on your Mac, and go after two weeks.
