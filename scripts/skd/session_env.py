"""The one reader of the session's environment (#1223): cloud or Mac, which session, which client.

No other script names a `CLAUDE_CODE_*` variable; `tests/test_session_env.py` fails when one does, and lists the exceptions.
Every reader takes an optional `environ` mapping and reads `os.environ` at call time otherwise, so a
test that patches the environment still drives it. No JavaScript reads them since #2510 retired
`bench-owner-inbox`'s `scripts/session-env.mjs`, whose only reader was `owner-page.mjs`.
"""

from __future__ import annotations

import hashlib
import os
import socket
import sys
from collections.abc import Mapping

# A Claude Code cloud session sets this to `true`, and it is never `true` locally
# (https://code.claude.com/docs/en/cloud-environments, SessionStart hooks; #905).
REMOTE = "CLAUDE_CODE_REMOTE"
SESSION_ID = "CLAUDE_CODE_SESSION_ID"
REMOTE_SESSION_ID = "CLAUDE_CODE_REMOTE_SESSION_ID"
ENTRYPOINT = "CLAUDE_CODE_ENTRYPOINT"
# `1` in a process Claude Code itself spawns (Bash tool, hook, status line), never in an IDE's
# terminal, which sets only `CLAUDECODE` (https://code.claude.com/docs/en/env-vars; #1688).
CHILD_SESSION = "CLAUDE_CODE_CHILD_SESSION"
# The program Claude Code runs each shell command through, named in the `env` of its settings (2.1.358, #3166).
SHELL_PREFIX = "CLAUDE_CODE_SHELL_PREFIX"
# Set in every GitHub Actions job (https://docs.github.com/en/actions/reference/variables-reference).
GITHUB_RUN_ID = "GITHUB_RUN_ID"

DESKTOP = "claude-desktop"
# shortcut: `cli` (interactive) is read from the Claude Code 2.1.316 binary and `sdk-cli`
# (`claude -p`) was observed on 2026-11-02; any other value is read as the CLI too. Add a value
# here when another client is observed with its own.
KNOWN_CLI = ("cli", "sdk-cli")


# The lane cache and coordinator window variables `bench backlog` sets (#1877).
CACHE_ENV = {"CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL": "1h", "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000"}


def missing_cache(environ: Mapping[str, str] | None = None) -> list[str]:
    """`NAME=value` for each CACHE_ENV variable the session lacks."""
    env = _env(environ)
    return [f"{key}={value}" for key, value in CACHE_ENV.items() if env.get(key) != value]


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def is_cloud(environ: Mapping[str, str] | None = None) -> bool:
    """True only in a Claude Code cloud session.

    shortcut: any other runner (a CI job, another vendor's cloud) reads as the Mac; supporting one
    is the issue's deferred Non-goal, and its test goes here and nowhere else (#1223)."""
    return _env(environ).get(REMOTE) == "true"


def on_own_machine(environ: Mapping[str, str] | None = None) -> bool:
    """True outside a cloud session and a GitHub Actions job, on any system: where the machine's own
    Claude login is the one in use (#3171)."""
    env = _env(environ)
    return not is_cloud(env) and not env.get(GITHUB_RUN_ID)


def on_mac(environ: Mapping[str, str] | None = None, platform: str | None = None) -> bool:
    """True on macOS outside a cloud session and a GitHub Actions job: where the Mac's own Claude
    login is the one in use (#2799). The Linux CI runner and a cloud session read False."""
    return (sys.platform if platform is None else platform) == "darwin" and on_own_machine(environ)


def is_agent(environ: Mapping[str, str] | None = None) -> bool:
    """True in a process a Claude Code session spawned, so never in the owner's own terminal."""
    return _env(environ).get(CHILD_SESSION) == "1"


def session_id(environ: Mapping[str, str] | None = None) -> str:
    """This client's session id, "" when unset."""
    return _env(environ).get(SESSION_ID, "")


def remote_session_id(environ: Mapping[str, str] | None = None) -> str:
    """The cloud session's id, "" when unset."""
    return _env(environ).get(REMOTE_SESSION_ID, "")


def cloud_session_name(environ: Mapping[str, str] | None = None) -> str:
    """A cloud session's stable public name: its remote session id, else `gha-<run id>` in a GitHub
    Actions runner, else `host-<8 hex>` hashed from the host name. The host name itself is never in
    it: `publish.py`'s scanner refuses a claim that holds one (#2456, #2459)."""
    env = _env(environ)
    if remote_session_id(env):
        return remote_session_id(env)
    if env.get(GITHUB_RUN_ID):
        return f"gha-{env[GITHUB_RUN_ID]}"
    return "host-" + hashlib.sha256(socket.gethostname().encode()).hexdigest()[:8]


def entrypoint(environ: Mapping[str, str] | None = None) -> str | None:
    """The client's entry point, None when unset."""
    return _env(environ).get(ENTRYPOINT)


def client_of(entry: str | None, remote: str | None = None) -> tuple[str, str]:
    """`cloud` in a Claude Code cloud session, `desktop` for Claude Desktop, else `cli`, with a note
    when the entry point is not a known one."""
    if remote == "true":
        return "cloud", ""
    if entry == DESKTOP:
        return "desktop", ""
    if entry in KNOWN_CLI:
        return "cli", ""
    return "cli", "unrecognized, read as cli"


def client(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """`client_of` for this environment."""
    env = _env(environ)
    return client_of(env.get(ENTRYPOINT), env.get(REMOTE))

