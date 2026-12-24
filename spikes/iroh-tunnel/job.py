"""One pirate job: job.py direct|local|public [steps] [--kill N] [--freeze N SECONDS]
Prints loss, timings, /info latency during steps, and whether every step was applied once."""

import base64, json, os, queue, secrets, signal, socket, statistics, subprocess, sys, tempfile, threading, time, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
mode = sys.argv[1]
steps = int(sys.argv[2]) if len(sys.argv) > 2 else 20
opt = lambda f, i=1: int(sys.argv[sys.argv.index(f) + i]) if f in sys.argv else None
kill_at, freeze_at, freeze_s = opt("--kill"), opt("--freeze"), opt("--freeze", 2)
from postlab.recipes import pirate

tmp = Path(tempfile.mkdtemp(prefix="iroh-spike-"))
key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
(tmp / "key").write_text(key); (tmp / "key").chmod(0o600)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
procs = []
# Own HOME, so an installed PostLab's sessions are never touched; the model cache is shared.
ENV = {**os.environ, "HF_HOME": os.environ.get("HF_HOME", str(Path.home() / ".cache/huggingface")), "HOME": str(tmp)}

def start(*args):
    p = subprocess.Popen([sys.executable, *map(str, args)], stdout=subprocess.PIPE, env=ENV,
                         stderr=open(tmp / f"err{len(procs)}", "w"), text=True)
    procs.append(p); q = queue.Queue(); p.seen = []
    def read():
        for line in p.stdout:
            try: e = json.loads(line)
            except ValueError: continue
            p.seen.append(e); q.put(e)
        q.put(None)
    threading.Thread(target=read, daemon=True).start()
    def wait(name, timeout=40):
        while (e := q.get(timeout=timeout)) is not None:
            if e.get("event") == name: return e
        raise SystemExit(f"{args[0]} ended before {name}: " + (tmp / f"err{procs.index(p)}").read_text()[-1500:])
    p.wait_for, p.q = wait, q
    return p

local = ["--local"] if mode == "local" else []
eng_args = ["--key-file", tmp / "key", "--port", port]
link = None
try:
    if mode == "direct":
        eng = start("-m", "postlab.engine", *eng_args); eng.wait_for("engine_ready"); base = port
    else:
        eng = start(HERE / "engine_iroh.py", *eng_args, *local)
        up = eng.wait_for("host_up")
        # public: dial by ID alone, as a pairing code would
        link = start(HERE / "tunnel.py", "link", up["id"], ",".join(up["addrs"]) if local else "-", *local)
        base = link.wait_for("link_up")["port"]
    info_ms, stop = [], threading.Event()
    def probe():
        while not stop.wait(0.5):
            t = time.monotonic()
            r = urllib.request.Request(f"http://127.0.0.1:{base}/v1/info", headers={"Authorization": f"Bearer {key}"})
            try: urllib.request.urlopen(r, timeout=10).read(); info_ms.append((time.monotonic() - t) * 1000)
            except OSError: pass
    began = time.monotonic()
    job = start("-m", "postlab.recipes.sl_basic", "--host", f"http://127.0.0.1:{base}", "--key-file", tmp / "key",
                "--data", pirate.TRAIN_PATH, "--steps", steps, "--out", tmp / "job", "--close-at-end",
                *os.environ.get("RECIPE_ARGS", "").split())
    threading.Thread(target=probe, daemon=True).start()
    at, saved = {}, None
    while (e := job.q.get(timeout=150)) is not None:
        ev = e.get("event")
        if ev == "step":
            at[e["step"]] = time.monotonic()
            if e["step"] == kill_at: time.sleep(0.15); link.send_signal(signal.SIGUSR1)
            if e["step"] == freeze_at:
                link.send_signal(signal.SIGSTOP)
                threading.Timer(freeze_s, lambda: link.send_signal(signal.SIGCONT)).start()
            if e["step"] == steps - 1 and link: link.send_signal(signal.SIGUSR2)
        if ev in ("error", "done"): last = e
    code = job.wait(30); stop.set()
    ss = sorted(at); gaps = [at[b] - at[a] for a, b in zip(ss, ss[1:])]
    applied = [e["step"] for e in eng.seen if e.get("event") == "train_step"]
    print(f"{mode} {steps} steps: exit {code}, total {time.monotonic()-began:.1f}s, step median {statistics.median(gaps):.3f}s, longest gap {max(gaps):.1f}s")
    print(f"  loss {last.get('first_loss')} -> {last.get('final_loss')}" if last["event"] == "done" else f"  ERROR {last}")
    print(f"  each step applied once: {applied == list(range(1, steps + 1))} ({len(applied)} on the host)")
    info_ms.sort(); print(f"  /info during the job: median {statistics.median(info_ms):.0f} ms, worst {info_ms[-1]:.0f} ms, n={len(info_ms)}")
    ad = tmp / "job/adapter/adapters.safetensors"
    print(f"  adapter {ad.stat().st_size/1e6:.1f} MB" if ad.exists() else "  NO ADAPTER")
    if link: print("  link:", [e for e in link.seen if e["event"] != "link_up"])
finally:
    for p in procs: p.poll() is None and (p.send_signal(signal.SIGCONT), p.terminate())
    for p in procs: p.wait(10)
    print("  logs in", tmp)
