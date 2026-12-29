# PostLab — V1 Capability Map

Status: **approved** 2026-12-20 (rev 2: one milestone tested through the app; Developer ID signing and notarization included in V1; rev 3, 2026-12-22: one window instead of Host and Rent modes, after the first two-Mac test)

**This is V1's map.** What's there now: [0.5](capability-map-0.5.md), then [0.6 and after](capability-map-0.6.md). Since 0.6 people connect by link instead of pairing Macs
([SPEC-connections](SPEC-connections.md)).

## Product in one paragraph

PostLab is Tinker-style LoRA post-training for Apple Silicon Macs. Anyone installs the
PostLab macOS app and can **share this Mac** (rent out an idle Mac, the *host*) and
**fine-tune** a model on someone else's Mac (the *renter*), from the same window. Renters either click through a no-code fine-tune in the
dashboard or write their own training loop with a Python SDK that uses Tinker's names
(`forward_backward`, `optim_step`, `sample`, `save_state`). The weights stay on the host.
The renter gets a LoRA adapter back. A marketplace that matches renters to hosts, with
PostLab as the middleman, comes after V1.

**V1 goal:** prove a single fine-tune job end to end between two Macs, driven only from
the app. The app starts and runs the Python engine and job processes itself. Nobody,
developer or friend, types terminal commands to run a job.

## Decisions

1. **The V1 engine is Python `mlx-lm` + `mlx`, run by the app as a background process.**
   The pieces it needs are installed and checked locally: mlx 0.33.0, mlx-lm 0.32.2,
   `linear_to_lora_layers`, `load_adapters`, `nn.value_and_grad` and `optim.AdamW`. A
   native Swift engine is deferred.
2. **Python runtime:** a signed `uv` binary ships inside the `.app`. On first launch, the
   app uses it to create a managed Python env (one-time download of about 300–500 MB) in
   `~/Library/Application Support/PostLab/`. *(Approved.)*
3. **The SDK copies Tinker's method names and meaning exactly:** `ServiceClient`,
   `create_lora_training_client`, `forward_backward`, `optim_step`, `sample`,
   `save_state`, futures with `.result()`, and the
   `Datum`/`ModelInput`/`target_tokens`/`weights` data shapes. *(Approved.)* This is
   name and behavior parity, not a promise that all of Tinker's cookbook runs unchanged.
4. **Network:** the renter calls the host directly over HTTP, using a host address
   (since 0.3 an encrypted iroh link, SPEC-network; before, Tailscale or the same LAN) and a pairing key. There is no central server in V1.
5. **One host serves one renter session at a time.**
6. **Test model:** `mlx-community/Qwen2.5-0.5B-Instruct-4bit`, or a similar small model
   that fits on the 8GB dev Mac. The friend's exact chip and RAM are not needed for V1.
   *(Approved.)* The host shows its chip and RAM to the renter when they pair, so we learn
   it then.
7. **"Try it" in the dashboard samples on the host** via `sample()`, the same as Tinker's
   sampling client. The renter's Mac never has to hold a large model.
8. **Distribution:** Developer ID signed, hardened runtime, notarized and stapled. This
   is not the App Store and the app is not sandboxed, because App Sandbox would block
   launching the Python engine. The signing identity is already installed on the dev Mac
   ("Developer ID Application").
9. **Apple Silicon and macOS 15 or later only** (14 before 0.3).

## Modules

| Module id | Responsibility | Depends on |
|---|---|---|
| `engine` | Host-side training service. Loads a base model with LoRA, keeps session state in memory, and runs `forward_backward` (cross_entropy), `optim_step` (AdamW), `sample`, `save_state` / load-from-state, and adapter export. HTTP API with key auth, one session at a time. | — |
| `sdk` | Python client package `postlab` with Tinker-shaped clients, types and futures, plus retries on dropped connections. | `engine` (API contract) |
| `recipes` | `sl_basic`, the "job". It runs on the renter's Mac: reads a chat or prompt/completion JSONL, tokenizes, runs the train loop through `sdk`, checkpoints, downloads the adapter, and emits JSON-lines progress (step, loss) that the app reads. | `sdk` |
| `app-shell` | The app container: first-launch Python env setup with the bundled `uv`; starting, watching and stopping the `engine` and `recipes` processes; a **Self-test** page that runs a whole job on one Mac over localhost. | `engine`, `recipes` (as processes it launches) |
| `app-window` | How it all fits together (0.2.0): one window with a sidebar, no modes; the menu bar item as a remote for it; first launch; the quit warning. | `app-shell`, `app-host`, `app-rent` |
| `app-host` | The **Share this Mac** page: one switch; showing the address and pairing key; guardrails (keep awake during a job, plugged-in only, memory cap); current job status. | `app-shell` |
| `app-rent` | The **Fine-tune** pages: connect to a host (address and key, showing its chip, RAM and online status); new fine-tune (model, dataset file, steps, learning rate); live loss chart and logs; download the adapter; "Try it" chat with the base and fine-tuned models side by side. | `app-shell` |
| `release` | A one-command build → sign (app and the `uv` inside it) → notarize → staple → `.dmg` script, using a notarytool keychain profile. No credentials in the repo. | `app-shell` |

**One milestone.** The modules are built in dependency order, but there is a single test
gate at the end: the app-driven test below. To avoid debugging everything at once, the
first thing built is a **thin slice through every module**. The app's Self-test button
starts the engine, runs a 5-step job on localhost, and shows the loss. Each module is then
filled out behind that working path.

```
thin slice: app-shell(Self-test) → engine → sdk → recipes   (one click, one Mac)
fill out:   engine, sdk, recipes → app-host, app-rent → release
gate:       app-driven test on two Macs (success criteria 1–2)
```

Each module gets its own spec under `spec/SPEC-<module-id>.md`, written in this order,
after this map is approved.

## V1 success criteria

1. **One-Mac Self-test (in the app):** clicking **Run Self-test** plays host and renter on the
   same Mac. It trains the test model for 50 steps on a toy dataset that teaches a
   distinctive behavior (always answer in pirate speak). Pass conditions:
   - training loss at the end is lower than at the start;
   - `adapters.safetensors` and `adapter_config.json` are saved on the renter side;
   - in "Try it", 5 held-out prompts show the learned behavior with the adapter and not
     without it.
2. **Two-Mac test (in the app):** your friend installs the notarized `.dmg` and turns on
   **Share this Mac**. You pair → train → watch the loss go down → download → compare in
   "Try it". The same pass conditions apply, and neither Mac uses the terminal.
3. **Signed and notarized:** on a Mac that has never run PostLab, the downloaded `.dmg`
   opens with at most macOS's standard "downloaded from the Internet" confirmation. It never
   shows the blocking "cannot be opened" or "Apple could not verify" dialog. `spctl -a -vv PostLab.app` reports
   `accepted, source=Notarized Developer ID`, and `stapler validate` passes.
4. **Security baseline:** the engine rejects any request without the correct key. It
   accepts only data and settings, never code from the renter. It deletes the renter's
   dataset and session files when the session ends.
5. **Resilience:** if the network drops for less than 60s, the SDK retries and training
   continues. If the host process restarts, the renter can resume from the last
   `save_state`.
6. **Host guardrails:** while a job runs, the Mac doesn't sleep. On battery, the host
   refuses new jobs (on by default, can be changed; when changed, it stops a job at 30%
   battery and takes new ones from 40%).

**Developer check (not a separate milestone):** a headless `pytest` end-to-end test runs
the same localhost pipeline that Self-test runs. A failure can then be debugged without
the GUI, and it can run in CI later.

## Out of scope (deferred to V2+)

- Marketplace coordinator, host discovery, one-tap pairing: V1 is direct pairing between friends.
- Payments and PostLab's 1% cut: the user said not to worry about money yet.
- Several renters per host, or several hosts per job: adds scheduling and sharding complexity.
- RL losses (`ppo`, `importance_sampling`, …), `forward_backward_custom`, DPO: V1 is supervised fine-tuning only.
- Full fine-tuning and DoRA: LoRA only, the same as Tinker.
- Native Swift engine (`mlx-swift-lm`): needs a spike first; the Python engine is already verified.
- Python packed fully inside the `.app` (offline install): V1 downloads it on first launch.
- Encrypting the dataset on the host, sandboxing jobs, any trust story beyond "it's your friend".
- App Store, auto-update (Sparkle): V1 shares a notarized `.dmg` directly.
- iPhone and iPad hosts.
- Uploading to the Hugging Face Hub, and GGUF/Ollama export.

## Resolved questions

1. **Notarization credentials:** a notarytool keychain profile already exists. The
   profile name is needed when the `release` spec is written.
2. **Duplicate certificates:** the release script picks one "Developer ID Application"
   identity by its SHA-1 hash.
3. **Bundle ID:** `com.srujan.postlab`.
