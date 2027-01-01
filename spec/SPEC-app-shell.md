# Spec: app-shell — V1

Status: **approved** 2026-12-20. Module id: `app-shell`. Launches the `engine`, the `gateway` (with Runs and Network in it), `link` and the programs of [`progress`](SPEC-progress.md) as child
processes. How it's built (Rust, Tauri, structure, tests) is in [SPEC-desktop](SPEC-desktop.md); this is what it does.

## Objective

`app-shell` is the container of the PostLab macOS app. It handles everything that isn't
Host- or Rent-specific:
- the window, its pages and the menu bar item (SPEC-app-window);
- first-launch setup of the Python runtime;
- a process runner that starts, watches and stops the Python commands;
- keeping keys in the Keychain.

## Tech stack

- macOS 15+ on Apple Silicon.
- Bundled resources:
  - a pinned `uv` binary (0.14.0, SHA-256 `9f29a3f2…6b63fb1`) at `Contents/Helpers/uv`, checked by SHA-256 when the build downloads it;
  - the `postlab` wheel, at `Contents/Resources/python/`;
  - `requirements.lock` next to it: `uv export --frozen --no-dev --extra engine
    --no-emit-project`. `build-app.sh` fails unless every line is an exact `==` pin (environment
    markers allowed) with at least one SHA-256 hash.

## Behavior

**App structure:** see [SPEC-app-window](SPEC-app-window.md) (0.2.0), which replaced the Host and
Rent modes: a regular app with a Dock icon, one window and a menu bar item. Bringing the window
forward also orders it to the front on the active Space, found by its identifier (its title is the
current page's). Closing it doesn't quit.

**First launch:** the welcome page, which installs by itself (SPEC-connections). The
window shows the same steps whenever the runtime isn't ready, which includes after an upgrade. PostLab also opens its page in the browser
once, at its very first start, so an invitation survives the download.

**Runtime setup** runs once per app version and is shown with a progress screen. It
downloads about 200 MB and takes a few minutes:
0. Remove any old `runtime/stamp.json` and `runtime/venv`, so nothing stale survives an upgrade.
1. `uv python install 3.11 --no-bin`, with `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR` and `UV_NO_CONFIG=1`, into
   `~/Library/Application Support/PostLab/runtime/python`. `--no-bin` is required: without it, uv
   writes a `python3.11` shortcut into the user's `~/.local/bin` (found by T1). The uv cache is
   `~/Library/Caches/PostLab/uv`, so Retry doesn't download everything again. uv's environment
   is only `HOME`, `PATH=/usr/bin:/bin` and those three variables; every uv call adds `--no-progress`.
2. `uv venv runtime/venv --python 3.11 --managed-python --clear`.
3. Write `runtime/requirements.txt`: the bundled `requirements.lock` plus
   `postlab @ file:///…/postlab-<v>-py3-none-any.whl --hash=sha256:<wheel sha>`, so the wheel is
   pinned by hash too. Then `uv pip install --python runtime/venv/bin/python --require-hashes
   -r runtime/requirements.txt`.
4. Write `runtime/stamp.json` with `{app_version, wheel_sha256}`. Setup runs again if the stamp
   is missing or doesn't match, or `venv/bin/python` is missing. The stamp is written last, so
   quitting mid-setup always means setup runs again next launch. The wheel builds
   reproducibly, so rebuilding the same source keeps the stamp valid.

If a step fails, the screen shows the step, the last 50 lines of uv output (stdout and stderr
together), the cause in plain words when it's the internet or a full disk, and a **Retry** button. Every attempt is appended to
`~/Library/Logs/PostLab/setup.log`.

**Dev mode:** when `POSTLAB_DEV_PYTHON_PROJECT=<repo>/python` is set, setup is skipped
and every command runs as `uv run --project $POSTLAB_DEV_PYTHON_PROJECT python -m …`.
Python edits then take effect on the next run without rebuilding the app. That's the
main developer experience.

**The process runner** (`process.rs`, `launcher.rs`):
- It launches `<venv>/bin/python -I -m <module> …`. It starts from a clean environment and keeps
  only `HOME`, `PATH` and `HF_HOME`, plus `TRANSFORMERS_NO_ADVISORY_WARNINGS=1` (advice that would only be noise in the log).
- Stdout is parsed line by line into an enum matching the
  [progress protocol](SPEC-progress.md). A line that doesn't parse is logged, not dropped silently.
- Stderr goes to `~/Library/Logs/PostLab/<module>-<date>.log`. The app has such a log too: which version ran, on what, and crashes. At each start, PostLab
  deletes its own dated logs older than 14 days. `setup.log`, and any file it doesn't know, stay.
- Blocking reads and `waitUntilExit()` run on one dedicated thread per child, and pipe fds are close-on-exec. Both were needed: T7 caught one child's
  stream waiting 10 s behind another child's blocked read.
- On stop it sends SIGTERM, then SIGKILL after 5 seconds. Every child gets
  `--parent-pid` and exits on its own if the app dies.
- On app quit, all children are stopped and their key files deleted before the app exits
  (the reader threads that normally delete them may not get to run).

**Secrets:**
- Keys live in the Keychain, as generic passwords under the service `com.srujan.postlab`: `person` (who this Mac is to those it's connected with), `link-identity` and
  `host-identity` (what others know this Mac by, for using theirs and for lending), and `host-key` (for programs on this Mac).
- When a child needs a key, the app writes a key file in `…/PostLab/run/` (folder `0700`)
  just before launch. Each child gets its own file, created `0600` by `open(O_CREAT|O_EXCL)` so
  it is never readable by anyone else, even briefly. It's deleted once that child
  has exited, however it ended (exit, failure, stop
  or failed launch). At launch the app sweeps any `*.key` left by a crash.
- Keys never appear on the command line or in logs.

**Copy report** (`report.rs`), for whoever helps with a problem:
- It has the version, macOS, chip and memory, sharing and connections, what's wrong now, the open run or else the newest one, and the last 40 lines of each
  log. Setup's log only if setup failed.
- Taken out: this user's folder and name, the names of all Macs, anything of 32 characters or more without a break (keys, links, IDs of Macs), IP and email
  addresses, and what a failed check quotes of somebody's data. A run's examples and answers are never looked at.
- PostLab sends it nowhere. People see the whole text, and copy it themselves.

## Testing strategy

- **By hand**, before a release: onboarding, setup failure and
  retry with Wi-Fi off (simulated by running the app under `sandbox-exec` with outbound network denied), `chat.py` trains on this Mac, quitting the app leaves no Python processes
  (`pgrep -f postlab` is empty).

## Boundaries

- **Always:** keep all Python work behind the process runner; run the core, interface and Python
  fast tests before committing.
- **Ask first:** turning on App Sandbox; changing the runtime location.
- **Never:** pass keys as command-line arguments or environment variables; run Python
  without `-I`; ship an unpinned or unhashed requirement.

## Success criteria

1. On a Mac that has never run PostLab: onboarding and then runtime setup
   pass, with no terminal used.
2. `chat.py` trains on the 8GB dev Mac, with no other Mac.
3. Quitting the app at any point, including during setup or training, leaves no child
   processes running.
4. In dev mode, editing a Python file and starting a run picks up the change without
   rebuilding the app.

## Out of scope (deferred)

- Fully offline install, with Python bundled in the `.app`.
- Localization.
