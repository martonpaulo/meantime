#!/usr/bin/env python3
"""Replace each secret in the text a tool gives back with `[secret hidden: KIND]` (#3166).

    secret_mask.py check         hook mode: the client's PostToolUse JSON on stdin, the masked output on stdout
    secret_mask.py run COMMAND   run one Bash tool command with its output through the mask, as `secret-shell.sh` asks
    secret_mask.py serve COMMAND run a stdio MCP server with each line it writes through the mask (#3211)

All start at `scripts/bench/hooks/secret_mask.py`, which hands in `rules`: the module that says what a secret is
(`scan_payload.py`, the one source of the token patterns). This module knows no pattern of its own; it finds where a
secret ends. It writes no log, and no message says what was hidden, only its kind.

`check` answers with the tool's own structure, its strings replaced: Claude Code 2.1.358 ignores any other shape and
shows the raw text, also when a hook fails or runs out of time (measured, #3166). So the work is done in a child
process, and when that fails or takes longer than SECONDS the parent answers with every text hidden.

`run` is the layer of a failed Bash call, for which Claude Code starts no `PostToolUse` hook. It keeps the command's
exit code, its order of stdout and stderr, its signals, and children that outlive it. When the rules cannot be loaded the
command's output is hidden, never shown.

`serve` is the layer of an MCP tool's error, for which Claude Code starts no `PostToolUse` hook either. It masks only
the server's output, one JSON-RPC message per line, and changes only its text values; its input and its errors go
straight to the client, and its exit code and signals stay.

shortcut: a secret with no known shape and no key name beside it, such as a password alone on a line, is not
recognised; `secret_commands.py` refuses the commands that print one. Add its shape to `scan_payload.py` when one is met.
"""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from hook_output import error  # the one form of a hook's error line (#1679)

SECONDS = 15  # the longest the mask may take for one call; the client gives the hook 30
READ = 65_536  # bytes read from a pipe at once
MARKER = 80  # the longest end marker of a private key
HELD = 65_536  # bytes kept back while a private key has not ended
LINE = 1_000_000  # a longer line is masked in parts
FAILED = "[output hidden: the secret mask failed]"
rules: Callable[[], ModuleType] | None = None  # -> the module with `token_hits` and `may_hold_token`

KEY_END = re.compile(r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
# What a key's body is made of, also with its line breaks written `\n` or behind a line number.
KEY_BODY = re.compile(r"(?:\\+[nrt]|[\s\"',|>+-]|\d+[\t:|]|(?:Proc-Type|DEK-Info|Version|Comment):[^\n\\]*|[A-Za-z0-9+/=]{16,}|[A-Za-z0-9+/]*={1,2})*")
KEY_LINES = re.compile(r"[A-Za-z0-9+/=]{20,}")
BEFORE_END = re.compile(r"(?:(?:^|\\+n|\n)[ \t]*(?:\d+[\t:|])?[A-Za-z0-9+/=]{4,})+(?:\\+n|\n)[ \t]*(?:\d+[\t:|])?\Z")
ESCAPED_QUOTE = re.compile(r"\\+(?=[\"'])")
SKIPPED = {"type", "media_type", "mimeType", "mime_type"}  # fields a client reads to know the structure


def hidden(kind: str) -> str:
    return f"[secret hidden: {kind}]"


def without_keys(text: str, judge: ModuleType) -> str:
    """TEXT with each private key block hidden, a block cut at either end included. A marker alone is no secret."""
    parts, start = [], 0
    for found in judge.PRIVATE_KEY.finditer(text):
        if found.start() < start:
            continue
        body = KEY_BODY.match(text, found.end()).end()
        end = KEY_END.search(text, found.end(), body + MARKER)  # the body's own characters include the marker's dashes
        body = end.end() if end else body
        if KEY_LINES.search(text, found.end(), body):
            parts += [text[start:found.start()], hidden("private key")]
            start = body
    text = "".join(parts) + text[start:]
    end = KEY_END.search(text)
    if end:
        before = BEFORE_END.search(text, max(0, end.start() - HELD), end.start())
        if before and KEY_LINES.search(before.group(0)):
            text = text[:before.start()] + "\n" + hidden("private key") + text[end.end():]
    return text


def masked_line(line: str, judge: ModuleType) -> str:
    """One line with each secret replaced. The rules read it without the backslash before a quote, so a JSON text
    inside another one is read as JSON."""
    plain, places, start = [], [], 0
    for found in ESCAPED_QUOTE.finditer(line):
        plain.append(line[start:found.start()])
        places.extend(range(start, found.start()))
        start = found.end()
    plain.append(line[start:])
    places.extend(range(start, len(line) + 1))
    view = "".join(plain)
    spans = []
    for column, category, value in judge.token_hits(view):
        if category == "private-key":
            continue
        end = column + len(value)
        quote = view[column - 1:column]
        if quote in ("'", '"'):  # a quoted value ends at its quote, also after a space
            close = view.find(quote, end)
            end = close if close >= 0 else end
        spans.append((column, end))
    text, last, shown = [], 0, 0  # `shown`: where the text after the last secret starts, its escaped quote included
    for column, end in sorted(spans):
        if column >= last:
            text += [line[shown:places[column]], hidden("token")]
        last = max(last, end)
        shown = places[last - 1] + 1
    return "".join(text) + line[shown:]


def may_hold(text: str, judge: ModuleType) -> bool:
    """False when TEXT holds no secret: a fast first look."""
    return bool(judge.may_hold_token(text) or KEY_END.search(text) or
                ("\\" in text and judge.may_hold_token(ESCAPED_QUOTE.sub("", text))))


def masked(text: str, judge: ModuleType) -> str:
    """TEXT with every secret replaced; the same object when it holds none."""
    if not may_hold(text, judge):
        return text
    text = without_keys(text, judge)
    return "".join(masked_line(line, judge) for line in text.splitlines(keepends=True))


def masked_value(value: object, judge: ModuleType, key: str = "") -> object:
    """VALUE with each string in it masked and its structure kept."""
    if isinstance(value, str):
        result = masked(value, judge)
        if result == value and key and "\n" not in value:  # a field whose name says what it holds
            pair = f'{key}: "'
            if any(column == len(pair) for column, _, _ in judge.token_hits(f'{pair}{value}"')):
                return hidden("token")
        return result
    if isinstance(value, list):
        return [masked_value(item, judge) for item in value]
    if isinstance(value, dict):
        if value.get("type") in ("image", "base64", "pdf"):
            return value
        return {name: item if name in SKIPPED else masked_value(item, judge, str(name)) for name, item in value.items()}
    return value


def all_hidden(value: object) -> object:
    """VALUE with every string hidden and its structure kept, so that the client accepts it."""
    if isinstance(value, str):
        return FAILED if value else value
    if isinstance(value, list):
        return [all_hidden(item) for item in value]
    if isinstance(value, dict):
        return {name: item if name in SKIPPED else all_hidden(item) for name, item in value.items()}
    return value


# Accepted by Claude Code 2.1.358 for Bash, Read and an MCP tool alike (measured, #3166): the answer when not even the
# call's own structure can be read. `settings_hooks.py` prints it too, when this script or Python is missing.
ANY_TOOL = {"type": "text", "stdout": FAILED, "stderr": "", "interrupted": False, "isImage": False,
            "file": {"filePath": "hidden", "content": FAILED, "numLines": 1, "startLine": 1, "totalLines": 1}}


def answer(output: object) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": output}}) + "\n"


def judged(response: object) -> str:
    """What the hook prints for one tool result: nothing when it holds no secret."""
    result = masked_value(response, rules())
    return "" if result == response else answer(result)


def in_child(response: object, seconds: float = SECONDS) -> str | None:
    """`judged` in a process of its own, or None when it failed or ran out of time: one long match cannot be
    interrupted from inside."""
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        code = 1
        try:
            os.close(reader)
            with os.fdopen(writer, "wb") as out:
                out.write(judged(response).encode("utf-8", "surrogatepass") + b".")
            code = 0
        except BaseException:  # noqa: BLE001  the parent hides the text, whatever went wrong
            code = 1
        finally:
            os._exit(code)
    os.close(writer)
    data, ended = b"", False
    end = time.monotonic() + seconds
    while True:
        ready, _, _ = select.select([reader], [], [], max(0.0, end - time.monotonic()))
        if not ready:
            break
        part = os.read(reader, READ)
        if not part:
            ended = True
            break
        data += part
    os.close(reader)
    if not ended:
        os.kill(child, signal.SIGKILL)
    _, status = os.waitpid(child, 0)
    if not ended or status != 0 or not data.endswith(b"."):
        return None
    return data[:-1].decode("utf-8", "surrogatepass")


def check(text: str) -> int:
    response: object = None
    known = False
    try:
        payload = json.loads(text)
        if "tool_response" not in payload:
            return 0  # an event with no result has nothing to hide
        response, known = payload["tool_response"], True
        result = in_child(response)
    except Exception:  # noqa: BLE001  whatever is wrong, the text is hidden
        result = None
    if result is None:
        result = answer(all_hidden(response) if known else ANY_TOOL)
    sys.stdout.write(result)
    return 0


class Stream:
    """The mask over output that arrives in parts: whole lines only, a private key held until it ends."""

    def __init__(self) -> None:
        self.rest = b""
        self.judge: ModuleType | None = None
        self.failed = self.told = False
        try:
            self.judge = rules()
        except Exception:  # noqa: BLE001  whatever is wrong, the text is hidden
            self.failed = True

    def feed(self, part: bytes, last: bool = False) -> bytes:
        self.rest += part
        cut = len(self.rest) if last or len(self.rest) > LINE else self.rest.rfind(b"\n") + 1
        ready = self.rest[:cut]
        if self.judge and not last:
            start = ready.rfind(b"-----BEGIN ")
            if start >= 0 and len(self.rest) - start < HELD and b"-----END " not in ready[start:]:
                cut = start
                ready = self.rest[:cut]
        self.rest = self.rest[cut:]
        return self.clean(ready)

    def clean(self, data: bytes) -> bytes:
        if not data:
            return b""
        if not self.failed:
            try:
                return masked(data.decode("utf-8", "surrogateescape"), self.judge).encode("utf-8", "surrogateescape")
            except Exception:  # noqa: BLE001
                self.failed = True
        if self.told:
            return b""
        self.told = True
        return FAILED.encode() + b"\n"


PROTOCOL = {"jsonrpc", "id", "method"}  # the fields of a JSON-RPC message the mask never changes
BROKEN = -32603  # JSON-RPC's code for an internal error


def message(line: bytes, judge: ModuleType | None) -> bytes:
    """One line an MCP server writes, each secret in its text values replaced: the same bytes when it holds none.
    A line that is no JSON is masked as text. With no JUDGE, or a mask that fails, a response becomes an error and
    any other line is left out."""
    body = line.rstrip(b"\r\n")
    end, text = line[len(body):], body.decode("utf-8", "surrogateescape")
    value: object = None
    try:
        if judge is None:
            value = json.loads(text)
            raise LookupError("the rules could not be loaded")
        if "\\" not in text and not may_hold(text, judge):  # a JSON escape may hide a secret from the first look
            return line
        try:
            value = json.loads(text)
        except ValueError:
            result = masked(text, judge)
            return line if result == text else result.encode("utf-8", "surrogateescape") + end
        result = [masked_value(item, judge) for item in value] if isinstance(value, list) else masked_value(value, judge)
        if isinstance(value, dict):
            result = {**result, **{name: value[name] for name in PROTOCOL & value.keys()}}
        return line if result == value else json.dumps(result).encode() + end
    except Exception:  # noqa: BLE001  whatever is wrong, the text is hidden
        if isinstance(value, dict) and "id" in value and "method" not in value:  # the call the client waits on fails
            failed = {"jsonrpc": "2.0", "id": value["id"], "error": {"code": BROKEN, "message": FAILED}}
            return json.dumps(failed).encode() + b"\n"
        return b""


class Messages:
    """`Stream` for an MCP server: whole lines only, however long, since a part of a message is no JSON."""

    def __init__(self) -> None:
        self.rest: list[bytes] = []
        try:
            self.judge: ModuleType | None = rules()
        except Exception:  # noqa: BLE001  whatever is wrong, the text is hidden
            self.judge = None

    def feed(self, part: bytes, last: bool = False) -> bytes:
        cut = len(part) if last else part.rfind(b"\n") + 1
        if not cut and not last:
            self.rest.append(part)
            return b""
        data, self.rest = b"".join([*self.rest, part[:cut]]), [part[cut:]]
        lines = data.split(b"\n")
        lines = [line + b"\n" for line in lines[:-1]] + [lines[-1]]
        return b"".join(message(line, self.judge) for line in lines if line)


def write(data: bytes) -> None:
    while data:
        data = data[os.write(1, data):]


def shell_of(command: str) -> str:
    """The shell the client wrote the command for: its snapshot's name says it."""
    found = re.search(r"/shell-snapshots/snapshot-([a-z]+)-", command)
    wanted = found.group(1) if found else ""
    own = os.environ.get("SHELL", "")
    if own and (not wanted or Path(own).name == wanted) and Path(own).is_file():
        return own
    return wanted and shutil.which(wanted) or "/bin/sh"


def run(command: str) -> int:
    return relay([shell_of(command), "-c", command], Stream, errors=True)


def serve(command: str) -> int:
    return relay(["/bin/sh", "-c", command], Messages, errors=False)  # `secret-shell.sh` ran it so before #3211


def relay(argv: list[str], mask: Callable[[], Stream | Messages], errors: bool) -> int:
    """ARGV with its output through MASK, and its errors too when ERRORS; its input is the caller's."""
    reader, writer = os.pipe()
    child = subprocess.Popen(argv, stdout=writer, stderr=writer if errors else None)
    os.close(writer)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):  # the command ends, then its last output is written
        signal.signal(number, lambda received, _frame: child.poll() is None and child.send_signal(received))
    ended, wake = os.pipe()  # tells the loop below that the shell has ended
    os.set_blocking(wake, False)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    signal.set_wakeup_fd(wake, warn_on_full_buffer=False)
    stream, open_pipe = mask(), True  # the rules load while the command starts
    while open_pipe and child.poll() is None:
        ready, _, _ = select.select([reader, ended], [], [])
        if ended in ready:
            os.read(ended, READ)
        if reader in ready:
            part = os.read(reader, READ)
            open_pipe = bool(part)
            write(stream.feed(part))
    child.wait()
    while open_pipe and select.select([reader], [], [], 0)[0]:
        part = os.read(reader, READ)
        open_pipe = bool(part)
        write(stream.feed(part))
    write(stream.feed(b"", last=True))
    if open_pipe and os.fork() == 0:  # a child of the command still writes: the call ends now, its mask stays
        try:
            while True:
                part = os.read(reader, READ)
                if not part:
                    break
                write(stream.feed(part))
            write(stream.feed(b"", last=True))
        finally:
            os._exit(0)
    if child.returncode < 0:
        signal.set_wakeup_fd(-1)
        if -child.returncode not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(-child.returncode, signal.SIG_DFL)
        os.kill(os.getpid(), -child.returncode)
    return child.returncode


def main(argv: list[str]) -> int:
    if argv[1:] == ["check"]:
        return check(sys.stdin.read())
    if argv[1:2] in (["run"], ["serve"]) and argv[2:]:
        return (run if argv[1] == "run" else serve)(" ".join(argv[2:]))
    error("secret_mask.py", "usage: secret_mask.py check | run COMMAND | serve COMMAND")
    return 1
