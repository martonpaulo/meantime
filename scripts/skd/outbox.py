#!/usr/bin/env python3
"""The local outbox of GitHub writes that failed through an incident, and their replay (#2054).

`gh_rest.Rest.call` retries a write that met a 5xx, a timeout or an empty reply. One that still fails
is kept here, one JSON file per write, named by when it was queued, so the order is the file order:

  {"id", "at", "method", "path", "payload", "error"}

A payload with a `body` carries the visible operation line ``**Outbox (outbox.py):** `<id>` `` at its end
(#3474); the old hidden `skd-op` marker is still read. GitHub stays the source of truth; the
outbox is only a delay.

  python3 outbox.py list      # one `queued <id> <method> <path> <at>` line each; exit 0 when empty, 1 when not
  python3 outbox.py replay    # sends the queue in order, at least 1 s apart

A replay first asks GitHub whether each write already landed (the marker, or the same body, on the
item it edits or among the items it adds to), so a write that landed behind a 502 is never sent
twice. It stops at the first write it cannot send or cannot check, keeping it and every later one.

The folder is `$BENCH_GH_OUTBOX_DIR`, else `<XDG state>/skd/gh-outbox`; `BENCH_GH_OUTBOX=off` turns the
outbox off, and a failed write then only fails.
"""

from __future__ import annotations

import datetime
import functools
import json
import os
import re
import secrets
import sys
import time
import uuid
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
CLI_DIR = SCRIPTS.parents[2] / "scripts" / "bench"  # where state_home.py and markers.py are
ID_BYTES = 3  # the random tail of an id, so two writes queued in one microsecond differ
REPLAY_GAP = 1.0  # seconds between two replayed writes: GitHub asks for serial writes with a pause


def folder(environ=None) -> Path | None:
    """The outbox folder, or None when `BENCH_GH_OUTBOX=off`."""
    env = os.environ if environ is None else environ
    if env.get("BENCH_GH_OUTBOX", "on") == "off":
        return None
    named = env.get("BENCH_GH_OUTBOX_DIR")
    if named:
        return Path(named)
    if str(CLI_DIR) not in sys.path:
        sys.path.append(str(CLI_DIR))
    import state_home  # noqa: PLC0415  the per-user roots (#1670)
    return state_home.state(env) / "gh-outbox"


LINE = "**Outbox (outbox.py):**"  # `markers.line("Outbox", "outbox.py")`, kept here so `marked` needs no import


@functools.cache
def marker() -> re.Pattern:
    """The op line, or the old hidden op marker in both spellings (#3474), imported on first use: gh_rest.py
    imports this module, and a tree that copies only this skill's scripts still loads it (#2536)."""
    if str(CLI_DIR) not in sys.path:
        sys.path.append(str(CLI_DIR))
    import markers  # noqa: PLC0415  the marker prefixes: read both, write one (#2536)
    return re.compile(r"\n*(?:" + markers.OPEN + r"op:([0-9a-z-]+) -->|" + re.escape(markers.line("Outbox", "outbox.py"))
                      + r" `([0-9a-z-]+)`)\s*\Z")


def marked(body: str, op: str) -> str:
    """`body` ending with the visible line of `op`, in place of any op line or marker it had (#3474)."""
    return marker().sub("", body).rstrip("\n") + f"\n\n{LINE} `{op}`"


def unmarked(body: str | None) -> str:
    return marker().sub("", body or "")


def queue(where: Path, method: str, path: str, payload: dict | None, error: str) -> str:
    """Keep one failed write; returns its id."""
    now = datetime.datetime.now(datetime.timezone.utc)
    op = now.strftime("%Y%m%dt%H%M%S%f") + "-" + secrets.token_hex(ID_BYTES)
    if isinstance(payload, dict) and isinstance(payload.get("body"), str):
        payload = dict(payload, body=marked(payload["body"], op))
    where.mkdir(parents=True, exist_ok=True)
    record = {"id": op, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "method": method, "path": path,
              "payload": payload, "error": error}
    temporary = where / f".{op}.{uuid.uuid4().hex}.tmp"  # one per call (#2978)
    try:
        temporary.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        temporary.replace(where / f"{op}.json")
    finally:
        temporary.unlink(missing_ok=True)
    return op


def pending(where: Path | None) -> list[dict]:
    """The queued writes, oldest first; an unreadable file is listed with its error."""
    if where is None or not where.is_dir():
        return []
    found = []
    for path in sorted(where.glob("*.json")):
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            found.append({"id": path.stem, "at": "?", "method": "?", "path": str(path), "error": str(error)})
    return found


def drop(where: Path, op: str) -> None:
    (where / f"{op}.json").unlink(missing_ok=True)


def lines(where: Path | None = None) -> list[str]:
    """One `queued` line per write still in the outbox, for backlog.py and the closing gate."""
    where = folder() if where is None else where
    return [f"queued\t{item['id']}\t{item['method']} {item['path']}\t{item['at']}" for item in pending(where)]


def replay(rest, where: Path, pause=time.sleep) -> tuple[list[str], int]:
    """(lines, status) after sending the queue in order through `rest` (a gh_rest.Rest): 0 when it is
    empty after, 1 when a write stays."""
    out, sent = [], False
    for item in pending(where):
        op, method, path, payload = item["id"], item["method"], item["path"], item.get("payload")
        if method == "?":
            out.append(f"unreadable\t{op}\t{item['error']}")
            return out, 1
        state, _found = rest.landed(method, path, payload)
        if state is None:
            out.append(f"unchecked\t{op}\t{method} {path}: GitHub could not be read; nothing was sent")
            return out, 1
        if state:
            drop(where, op)
            out.append(f"landed\t{op}\t{method} {path}: already on GitHub, not sent again")
            continue
        if sent:
            pause(REPLAY_GAP)
        try:
            rest.call(method, path, payload, queue=False)
        except Exception as error:  # noqa: BLE001  the transport's Failed, kept for the next replay
            out.append(f"failed\t{op}\t{method} {path}: {error}")
            return out, 1
        sent = True
        drop(where, op)
        out.append(f"sent\t{op}\t{method} {path}")
    return out, 0


def main(argv: list[str]) -> int:
    if argv not in (["list"], ["replay"]):
        sys.stderr.write("usage: outbox.py list|replay\n")
        return 2
    where = folder()
    if argv == ["list"]:
        found = lines(where)
        print("\n".join(found) if found else "outbox\tempty")
        return 1 if found else 0
    if where is None:
        print("outbox\toff")
        return 0
    sys.path.insert(0, str(SCRIPTS))
    import gh_rest  # noqa: PLC0415
    out, status = replay(gh_rest.Rest(gh_rest.default_runner, cache=False), where)
    print("\n".join(out) if out else "outbox\tempty")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
