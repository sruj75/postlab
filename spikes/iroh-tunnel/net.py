"""Tunnel cost without the model: net.py local|public|relay [MB]
relay: the host can't use UDP (sandbox-exec), so iroh has to fall back to a public relay."""

import functools, http.server, json, signal, statistics, subprocess, sys, threading, time, http.client
from pathlib import Path

HERE = Path(__file__).parent
mode, mb = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 64
print = functools.partial(print, flush=True)
BLOB = bytes(1 << 20)
SANDBOX = '(version 1)(allow default)(deny network-outbound (remote udp "*:*"))(allow network-outbound (remote udp "*:53"))'

class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/kb/"):
            b = BLOB[: int(self.path[4:]) << 10]
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        n = mb if self.path == "/big" else 0
        self.send_response(200); self.send_header("Content-Length", str(n << 20 or 2)); self.end_headers()
        for _ in range(n): self.wfile.write(BLOB)
        if not n: self.wfile.write(b"ok")
    def do_POST(self):
        left = int(self.headers["Content-Length"])
        while left: left -= len(self.rfile.read(min(left, 1 << 20)))
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
local = ["--local"] if mode == "local" else []
wrap = ["sandbox-exec", "-p", SANDBOX] if mode == "relay" else []
run = lambda *a, w=[]: subprocess.Popen([*w, sys.executable, str(HERE / "tunnel.py"), *map(str, a), *local], stdout=subprocess.PIPE, text=True)
t = time.monotonic(); host = run("host", srv.server_port, w=wrap); up = json.loads(host.stdout.readline())
print(f"{mode}: host online in {time.monotonic()-t:.1f}s, relay {'yes' if up['relay'] else 'none'}")
link = run("link", up["id"], ",".join(up["addrs"]) if local else "-", w=wrap)
try:
    port = json.loads(link.stdout.readline())["port"]
    def rtts(p, n=60):
        c = http.client.HTTPConnection("127.0.0.1", p, timeout=30); out = []
        for _ in range(n):
            t = time.monotonic(); c.request("GET", "/"); c.getresponse().read(); out.append((time.monotonic() - t) * 1000)
        return out
    def one(p):
        t = time.monotonic(); c = http.client.HTTPConnection("127.0.0.1", p, timeout=30); c.request("GET", "/"); c.getresponse().read(); return (time.monotonic() - t) * 1000
    print(f"  first request {one(port):.0f} ms", link.stdout.readline().strip())
    a, b = rtts(srv.server_port), rtts(port, 10 if mode == "relay" else 60)
    print(f"  round trip: loopback {statistics.median(a):.1f} ms, tunnel {statistics.median(b):.1f} ms (worst {max(b):.0f})")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    if mode == "relay":  # bulk stalls here, so go up in size and stop at 40 s
        t0 = time.monotonic()
        for kb in (16, 64, 128, 256, 512, 1024):
            for verb in ("GET", "POST"):
                t = time.monotonic()
                if verb == "GET": c.request("GET", f"/kb/{kb}")
                else: c.request("POST", "/", body=BLOB[: kb << 10])
                c.getresponse().read(); s = time.monotonic() - t
                print(f"  {verb} {kb} KB: {s:.2f} s = {kb/s:.0f} KB/s")
            if time.monotonic() - t0 > 40: break
        raise SystemExit
    t = time.monotonic(); c.request("GET", "/big"); r = c.getresponse(); n = 0
    while (d := r.read(1 << 16)) and time.monotonic() - t < 15: n += len(d)
    print(f"  download {n>>20} MB: {n/1e6/(time.monotonic()-t):.1f} MB/s, complete {n == mb << 20}")
    if d: c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)  # stopped after 15 s: start fresh
    up_mb = min(mb, 32) if mode != "relay" else 1; t = time.monotonic(); c.request("POST", "/", body=bytes(up_mb << 20)); c.getresponse().read()
    print(f"  upload {up_mb} MB: {up_mb*1.048576/(time.monotonic()-t):.1f} MB/s")
    link.send_signal(signal.SIGUSR2); print(" ", link.stdout.readline().strip())
finally:
    link.terminate(); host.terminate()
