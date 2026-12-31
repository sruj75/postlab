#!/usr/bin/env python3
"""Downloads a tart image in pieces that can be resumed, then hands it to tart from this Mac.

tart's own download slows to a crawl on long connections to ghcr.io. Used by scripts/vm.sh get:
    vm-image.py <repository> <tag> <folder> <name of the new VM>
"""

import hashlib
import http.server
import json
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO, TAG, FOLDER, NAME = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
KIND = "application/vnd.oci.image.manifest.v1+json"
BLOBS = f"https://ghcr.io/v2/{REPO}/blobs/"


def token() -> str:
    url = f"https://ghcr.io/token?scope=repository:{REPO}:pull"
    with urllib.request.urlopen(url, timeout=30) as answer:
        return json.load(answer)["token"]


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return "sha256:" + hashlib.file_digest(file, "sha256").hexdigest()


def fetch(blob: dict) -> None:
    done, part = FOLDER / blob["digest"], FOLDER / (blob["digest"] + ".part")
    while not done.exists():
        if not part.exists() or part.stat().st_size < blob["size"]:
            # Under 150 KB/s for 20 s: a new connection is faster. It carries on from where it was.
            slow = ["--speed-limit", "150000", "--speed-time", "20", "--connect-timeout", "20"]
            try:
                auth = f'header = "Authorization: Bearer {token()}"\n'
            except OSError:
                time.sleep(15)
                continue
            url = BLOBS + blob["digest"]
            curl = ["curl", "-sfL", "-C", "-", *slow, "-K", "-", "-o", str(part), url]
            if subprocess.run(curl, input=auth, text=True).returncode:
                time.sleep(2)
        if part.exists() and part.stat().st_size >= blob["size"]:
            if sha256(part) == blob["digest"]:
                part.rename(done)
            else:
                part.unlink()  # damaged: once more


def show(blobs: list[dict]) -> None:
    total, before = sum(b["size"] for b in blobs), None
    while True:
        have = sum(f.stat().st_size for f in list(FOLDER.glob("sha256:*")) if f.exists())
        speed = f", {(have - before) / 30e6:.1f} MB/s" if before is not None else ""
        now = time.strftime("%H:%M:%S")
        print(f"{now} {have / 1e9:.2f} of {total / 1e9:.1f} GB{speed}", flush=True)
        before = have
        time.sleep(30)


class Registry(http.server.BaseHTTPRequestHandler):
    """Just enough of a registry for `tart clone`."""

    def do_GET(self) -> None:
        name = self.path.rsplit("/", 1)[-1]
        path = FOLDER / ("manifest.json" if "/manifests/" in self.path else name)
        if self.path.rstrip("/") == "/v2":
            self.answer(b"{}", "application/json")
        elif path.is_file():
            # A cut connection carries on: tart then asks for "bytes=<start>-" and insists on a 206.
            size, start = path.stat().st_size, 0
            if (asked := self.headers.get("Range", "")).startswith("bytes="):
                start = int(asked[6:].split("-")[0])
            self.send_response(206 if start else 200)
            is_list = path.name == "manifest.json"
            self.send_header("Content-Type", KIND if is_list else "application/octet-stream")
            self.send_header("Content-Length", str(size - start))
            if start:
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.end_headers()
            with path.open("rb") as file:
                file.seek(start)
                while piece := file.read(1 << 20):
                    self.wfile.write(piece)
        else:
            self.send_error(404)

    def answer(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


FOLDER.mkdir(parents=True, exist_ok=True)
manifest = FOLDER / "manifest.json"
if not manifest.exists():
    asked = urllib.request.Request(f"https://ghcr.io/v2/{REPO}/manifests/{TAG}")
    asked.add_header("Authorization", f"Bearer {token()}")
    asked.add_header("Accept", KIND)
    with urllib.request.urlopen(asked, timeout=30) as answer:
        manifest.write_bytes(answer.read())
listed = json.loads(manifest.read_bytes())
blobs = [listed["config"], *listed["layers"]]
threading.Thread(target=show, args=(blobs,), daemon=True).start()
with ThreadPoolExecutor(8) as pool:
    list(pool.map(fetch, {b["digest"]: b for b in blobs}.values()))
print("downloaded and checked; unpacking", flush=True)
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Registry)
threading.Thread(target=server.serve_forever, daemon=True).start()
image = f"127.0.0.1:{server.server_port}/{REPO}:{TAG}"
sys.exit(subprocess.run(["tart", "clone", "--insecure", image, NAME]).returncode)
