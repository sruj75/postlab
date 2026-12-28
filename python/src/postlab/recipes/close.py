"""Finish: end a session on the host and delete its files there (SPEC-recipes, Amendment A1).

    python -m postlab.recipes.close --host URL --key-file KEY --session s_…

Prints ``{"session_id", "deleted": true}``, or ``"deleted": false`` when the host had
already forgotten it (closing twice is fine). ``--keep-saved`` ends the session but leaves its
files, for a run whose script may go on from them. Other failures print ``{"error": …}`` and
exit 1.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TextIO

from postlab import _client
from postlab import _types as types
from postlab._keys import read_key
from postlab._parent import watch_parent


def main(argv: list[str] | None = None, stdout: TextIO | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m postlab.recipes.close")
    ap.add_argument("--host", required=True)
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--keep-saved", action="store_true", help="only free the host's memory")
    ap.add_argument("--parent-pid", type=int, help="exit if this process (the app) goes away")
    args = ap.parse_args(argv)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    stdout = stdout or sys.stdout
    service = _client.ServiceClient(base_url=args.host, api_key=read_key(args.key_file))
    try:
        keep = "?keep_saved=true" if args.keep_saved else ""
        service._http.delete(f"/v1/sessions/{args.session}{keep}", types.DeleteSessionResponse)
        result = {"session_id": args.session, "deleted": True}
    except _client.APIError as e:
        if e.code != "session_not_found":
            stdout.write(json.dumps({"error": {"code": e.code, "message": e.message}}) + "\n")
            return 1
        result = {"session_id": args.session, "deleted": False}
    stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
