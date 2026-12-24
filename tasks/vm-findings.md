# What the clean VM found (0.5.0)

PostLab on a clean macOS 15.7.7 in a virtual machine (`scripts/vm.sh`), used like a new user, with this Mac (M2, 8 GB,
macOS 26) as the other one. Speed isn't judged in the VM. Pictures and logs: `.context/vm`, `/Volumes/T9/VMs/logs`.

**Networks:** the VM goes out through this Mac, so the two share one internet connection. Each test says which path it used.

## Round 1, 2026-12-24

### Works
- Installs and opens; the welcome page; the GPU works in the VM (loss and gradient match the CPU's).
- Setup with the internet cut (packets dropped): says "Failed" after 89 s, then carries on by itself once it's back.
- App killed (`kill -9`) during setup: the log says so at the next start, and setup finishes. Downloaded: 222 MB.

- The local network question answered **Don't Allow**: everything below still worked.
- The VM found this Mac by itself, seconds after setup. No key, no link.
- A 50-step job from the VM to this Mac. Path: **Direct** (one Mac, one internet connection). Its network was cut for 33 s
  at step 18: the page said so, and the job carried on. Final loss 0.8287, exactly that of an undisturbed job.
  Result (65 MB) in 8.8 s, Try it, and Finish left nothing on the host.
- The same through a relay: with UDP blocked in the VM it took over by itself (**Through a relay**, 240 ms) and trained.
- PostLab killed during a job: no processes left behind, the job is listed as Stopped, and PostLab opens again.

### Findings
| # | What happened | Cause | Fix | Test |
|---|---|---|---|---|
| 1 | No internet in setup: "Install Python 3.11 failed: uv exited with code 2" | the tool's exit code was shown as the reason | it says there's no internet connection | `setup.rs: no_internet_and_a_full_disk_are_said_in_plain_words` |
| 2 | **Self-test stopped at step 18 with "For further information visit https://errors.pydantic.dev…"** (macOS 15.7.7) | A training spike: one gradient reached 157,696, and 4-bit layers compute in float16, which ends at 65,504, so it became NaN. The weights that broke there broke on macOS 26 too, so any job on any Mac could hit it. Came with PyTorch (0.5) | the step is computed again, scaled down; direction equal to 32-bit (cosine 1.0000). If that isn't enough, a readable error. Normal jobs: all 50 steps identical to before | `test_session.py: test_a_gradient_too_big_for_float16…`, `test_broken_numbers…`, `test_a_loss_that_is_not_a_number…` |
| 3 | Full disk in setup: "uv exited with code 2", and "This is usually the internet connection" | same as 1 | it says the disk is full, and how much to free | same as 1 |
| 4 | A healthy host turned "Offline" and "Can't reach it" for a moment, again and again, and Train went grey | PostLab asks a host every 5 s on a kept connection; the host closes connections after 5 idle seconds, just as it's used again. 6 of 12 questions failed | a new connection for each question (it's to this Mac's own link, so it costs nothing) | `hosts.rs: a_host_that_closes_used_connections_is_online` |
| 5 | PostLab killed in the middle of a job: the host stayed "Busy" for 30 minutes, with nothing the renter could do about it. A failed job did the same | the job's session stayed open on the host, and PostLab didn't know its id | a job writes down which session it opened, and PostLab closes that one itself once it reaches the host again | `test_sl_basic.py`, `jobs.rs: a_job_that_was_cut_off_or_failed_says_which_session_it_left`, `app.rs: a_job_that_failed_frees_its_host_by_itself` |
| 6 | With 2 fixed, the Self-test did all 50 steps on macOS 15 and then ended at the third answer with "Internal Server Error" | The VM's GPU hung ("Caused GPU Hang Error") while the engine held 4 GB of the VM's 4 GB. Most of that was PyTorch's cache from training, kept for nothing (tensors: 0.2–0.6 GB). The same job on this Mac's own GPU finished | the cache goes back to the Mac once the job is trained: 3,971 → 1,480 MB, same losses. Also good for a host that waits for Finish. A GPU that fails says so in plain words, and isn't asked again for a minute | `test_guards.py: test_memory_kept_for_training_is_given_back_once_it_is_trained`, `test_a_gpu_that_gives_up_says_so_once` |
| 7 | Quitting with a job running still warned that "its host may stay busy for up to 30 minutes" | true until fix 5 | "Your fine-tune will stop, and it can't be carried on." | `window.rs: quitting_asks_only_when_a_job_would_be_lost` |
| 8 | The engine of 0.5.0 calls itself 0.2.1 (only seen in its answers and logs) | the version was written down twice | it comes from the installed package | `test_guards.py: test_health_says_the_version_it_is` |
| 9 | **The disk filled up during a job: the finished model was lost**, with "OSError: [Errno 28] No space left on device" | saving the result failed, which ended the job, though the host still had the model | the job waits with the result and saves it once there's room, without downloading again; training goes on when its own log can't be written; plain words | `test_sl_basic.py: test_a_full_disk_waits_with_the_result…`, `test_a_job_trains_on_while_its_own_log…`, `jobs.rs: a_result_that_doesnt_fit_on_the_disk_is_waited_for` |
| 10 | A host without internet said "Ready for a job: someone can start a job here at any time", above "No internet connection: nobody can reach this Mac" | the title didn't look at the connection | the title says "No internet connection", in yellow | `sharing.rs: an_engine_that_never_gets_online_is_offline` |

Script fixes on the way: `vm-image.py` couldn't resume when tart asked for the rest of a piece; `vm.sh` hung when a connection died.

## Round 2, 2026-12-25: a new VM, with fixes 1–6

### Works
- First setup in 2½ minutes. The local network question answered **Allow** this time. This Mac was found by itself, **Direct**.
- **Restart from the Apple menu during a job**: PostLab asks first; after Quit the Mac restarts. After login PostLab is
  back with sharing on, the job is listed as Stopped, and its host was free 30 s after login, by itself (fix 5).
- **Killed during a job** (round 1's VM, fixed build): the host was free 7 s after PostLab opened again.
- **At login** (PostLab was closed before the restart): in the menu bar, no window, sharing on.
- **Update from a local server**, 0.5.0 → 0.5.1, both by hand and in the background as at login: 2 seconds, the log says
  "closed" both times, signature valid, the Python part updated too, sharing on, and macOS asked nothing.
- **Self-test on macOS 15.7.7 passed**: 50 steps, loss 4.53 → 1.01, 5 of 5 pirate answers (it failed twice in round 1). 19
  minutes, because the VM has only 4 GB and swaps: not a speed to go by.
- Quit leaves no processes.
- **A whole job, Direct**, with a dataset chosen from the Desktop, full of HTML and a script: it stays text in the file
  name, questions and answers. Internet cut for 31 s at step 15: "Can't reach…", then on by itself 22 s after it was back.
  Try it works; Finish left nothing on the host.
- **A whole training Through a relay** (UDP blocked in the VM): 50 steps, final loss 0.83 as always. When UDP was allowed
  again during the download, that moved to Direct by itself.
- Different versions (0.5.1 and 0.5.0) don't work together, and the page says so.
- The host's own internet cut: "Connecting…" within 21 s, "No internet connection" within 38 s, back within 8 s.

### Seen, not changed
- After a restart with "Reopen windows", macOS and the login item both open PostLab. The second one leaves at once, as it
  should, but the Dock may show a second icon among the recent apps.

## Round 3, 2026-12-25: another new VM, with all fixes (1–10)

- Setup with the internet gone for 25 s in the middle: it carried on without noticing.
- **The disk full during a job** (Direct): it trained to the usual loss, 0.8287, said "This Mac's disk is full, so your trained
  model can't be saved yet", and saved it by itself once there was room. All 50 steps are in its log.
- The host without internet says so in its title. Sharing off: gone from the other Mac's list in 14 s; on: back in 21 s.
- **New key**: sharing carries on and this Mac still sees the VM. (That others get the new key: `tests/group_real.rs`.)
- PostLab killed during a job **Through a relay**: nothing left running, the host free 6 s after it opened again.
- Restart during a job: closed properly, back after login with sharing on, the host free.
- **Self-test passed** (macOS 15, 4 GB): 4.53 → 1.01, pirate in 5 of 5 answers, 24 min.
- **The update by itself**, opened in the background as at login: 0.5.0 → 0.5.1 in 3 s, no window, no question.
- The logs: no crash of PostLab, and one "didn't close properly", which was the `kill -9`. With the disk full, the settings
  couldn't be saved either; the file stayed whole, and the next save has everything.

**Nothing new found, so the testing stops here.**

Found next to it, by the accessibility check on this Mac (not in the VM): the setup log's name, "Newest output", was on an
element without a role, so a screen reader may skip it. Fixed, with a test over every page.
