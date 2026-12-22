# N1 spike results: a real job through iroh

Run on 2026-12-22 on the dev Mac (M2, 8 GB, macOS 26.5.2), Python `iroh==2.0.0`, both ends on the
same Mac in separate processes. The iroh endpoint ran inside the real engine's process.

**Go.** iroh stays in Python; the Rust helper isn't needed.

| Check | Result |
|---|---|
| 50-step pirate job, dialed by endpoint ID alone, connection killed at step 20 | ✅ loss 4.6185 → 1.0147, all 50 steps applied once, 70.4 MB adapter back |
| The same job without iroh | ✅ the same first and final loss, to the last digit |
| Killed mid-job (12 light steps) | ✅ reconnected in 5 ms, each step applied once |
| Renter's side frozen for 35 s | ✅ the job waited, then carried on, each step applied once |
| `/info` during training | ✅ median 6–38 ms; up to 4.6 s with the Mac short on memory, and 5.4 s without iroh |
| Connecting by ID, the first time | 0.7–1.7 s; the host is online 3–4 s after start |
| Added time per request, direct | under 1 ms |
| Speed, direct | 15–17 MB/s down, 15–18 MB/s up |
| Request time through a public relay | about 100 ms |
| **Speed through a public relay** | **61 KB/s, both ways, flat from 128 KB to 1 MB.** The connection itself does 71 Mbps up, so this is the relay's limit |

## What this means

- Training works even through a relay, because each step sends little.
- The adapter doesn't: 70 MB takes about 20 minutes there, against 5 seconds direct. So downloads must
  resume and show progress (task N5).
- Both ends must be able to rely on a new connection at any time. The SDK's retries and idempotency keys
  already handle that; nothing needed changing.

## Not shown here

- Two Macs on different networks, and whether they connect directly (N11).
- The macOS local network prompt (N9).
- Step times: the Mac was swapping, so steps took 0.2–5 s with or without iroh. Only the network
  numbers, measured without the model, are worth comparing.

Reproduce: `spikes/iroh-tunnel/run.sh spikes/iroh-tunnel/job.py public 50 --kill 20`, and
`… net.py local|public|relay`. "relay" blocks UDP with `sandbox-exec` to force the relay.
