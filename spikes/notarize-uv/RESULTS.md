# T1 spike results: notarized app plus Python/MLX downloaded at runtime

| | Dev Mac (local build, not quarantined) | Friend's Mac (the fresh-install test) |
|---|---|---|
| Hardware | Apple M2 · 8 GB · macOS 26.5.2 | Apple M1 Pro · 16 GB · macOS 26.7.3 |
| How it got there | `open build/spike/PostLabSpike.app` | Notarized `PostLab-Spike-0.0.1.dmg` sent over, installed to `/Applications` |
| Bundled uv 0.14.0 runs | ✅ | ✅ |
| `uv python install 3.11 --no-bin` | ✅ 2.7 s | ✅ 4.1 s |
| venv (`--managed-python`) | ✅ | ✅ |
| `uv pip install mlx==0.33.0` (~79 MB) | ✅ 1m26s | ✅ 1m10s |
| MLX runs on the Metal GPU (`array([2])`) | ✅ | ✅ |
| Downloaded files carry no quarantine flag | ✅ 0 | ✅ 0 |

Notarization: submission `ad488f72-2c40-41c4-a496-060a6e635173`, Accepted and stapled.
`spctl` reports `source=Notarized Developer ID` for the `.dmg` and for the app inside it.

## Conclusion

**Go.** A Developer ID signed, hardened-runtime, non-sandboxed app can bootstrap a
uv-managed Python env and run MLX on the GPU on a Mac that has never seen it. The fallback
(Python packed inside the `.app`) isn't needed for V1.

What we learned, now in the specs:
- Bundled helper executables go in `Contents/Helpers/`. `Bundle.url(forAuxiliaryExecutable:)`
  doesn't look there, so build the path explicitly.
- `uv python install` must use `--no-bin`. Otherwise it writes into the user's `~/.local/bin`.
- Notarized apps still show macOS's standard first-open confirmation. Our criterion is
  "never blocked", not "no prompt at all".
