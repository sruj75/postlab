# PostLab

LoRA fine-tuning on a friend's Mac. One person shares an idle Apple Silicon Mac, another sends it a
fine-tune job from the PostLab app, and gets the trained adapter back. The Python SDK uses the same names as
[Tinker](https://thinkingmachines.ai/tinker/) (`forward_backward`, `optim_step`, `sample`, `save_state`).

**Status:** V1 is a test of one job between two Macs, and that works. It isn't ready for general use: a network
drop during a job hangs it, among [other open issues](docs/v1-results.md#open-after-v1).

## What's here

| Folder | What it is |
|---|---|
| `python/` | The engine that trains on the host (MLX), the SDK, and the training job (`sl_basic`) |
| `app/` | The macOS app (SwiftUI). It runs the Python parts itself |
| `scripts/` | Build the app, and make a signed, notarized `.dmg` |
| `spec/` | What each part does and why. Start with `capability-map.md` |
| `tasks/` | The plan and the task list |
| `docs/` | Manual checks and the two-Mac test results |

## Develop

Needs an Apple Silicon Mac with macOS 14 or later, Xcode and [uv](https://docs.astral.sh/uv/).

```sh
uv run --project python pytest python/tests -q    # Python tests
swift test --package-path app                     # Swift tests
scripts/build-app.sh                              # build/PostLab.app
open -n --env POSTLAB_DEV_PYTHON_PROJECT="$PWD/python" build/PostLab.app   # run it on this checkout's Python
```

`scripts/release.sh` makes the `.dmg`. It needs a Developer ID certificate and a notary profile
(`spec/SPEC-release.md`).

## Security

Only pair with people you trust. A pairing code contains the key to the host, and over plain Wi-Fi it travels
unencrypted; Tailscale encrypts it. The host accepts data and settings, never code.
