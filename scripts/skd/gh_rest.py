#!/usr/bin/env python3
"""Run a `gh issue`, `pr` or `run` command; answer it through REST when GraphQL is refused (#678).

A Claude Code cloud session reaches GitHub through a proxy that refuses GraphQL, and with it every
`gh issue` and `gh pr` subcommand, `search/issues`, and the numeric `repositories/{id}/...` paths
that `gh api --paginate` follows. Only `gh api repos/{owner}/{repo}/...` works there, so this module
pages by `page=N` and never by the `Link` header.

`run()` is a drop-in for `subprocess.run(["gh", *args], ...)`: it runs `gh` as asked, and only when
the answer is the proxy's GraphQL refusal, or an older `gh`'s `Unknown JSON field` for a field the
REST shape has (#971), does it answer these forms through REST, with the same output `gh` gives:

  issue view <N> [--repo R] --json <fields>
  issue list [--repo R] [--state open|closed|all] [--limit N] [--label L]... [--search TERMS] --json <fields>
             (TERMS may be clauses `in:title WORD` or `label:"NAME"` joined by ` OR `, #3505)
  issue edit <N> [--repo R] (--body-file - | --body B | --title T | --add-label L | --remove-label L)...  (labels: #905)
  issue comment <N> [--repo R] (--body-file - | --body B)
  issue close <N> [--repo R] [--reason completed|"not planned"|duplicate] [--duplicate-of D]
  pr view <N> [--repo R] --json <fields>                 (#903; no closingIssuesReferences in REST)
  pr list [--repo R] [--state open|closed|merged|all] [--head B] [--limit N] --json <fields>   (#1221)
  pr checks <N> [--repo R] --json <check fields>         (the head commit's check runs, #1221)
  run list --commit SHA [--repo R] [--limit N] --json <fields>
  run list --branch B [--workflow FILE] [--repo R] [--limit N] --json <fields>   (a batch run, #983)
  run view <ID> [--repo R] --json <fields>

Each `--json` form above also takes `--jq EXPR`, applied with `jq -r` as `gh` applies it (#1221).
Any other form keeps the refusal. A failure that is the proxy's repository refusal (a session scope
without the repository, or a numeric path) gains a `fix:` line naming `add_repo` (#1208). As a command it runs any `gh` command under `gh_env()`, which
is how `gh_env.sh` gives shell scripts the same rule (#943). `gh_rest.py issue list ...` is the
same call, so an agent in a cloud session searches for duplicates with it:

  python3 gh_rest.py issue list --repo OWNER/NAME --state all --search "<terms>" --json number,title,state,url

Review threads have no `gh` command, so this module gives them one (#1221). It asks GraphQL first,
as the Mac answers it, and on the proxy's refusal uses the cloud's CCR routes,
`GET …/pulls/{n}/ccr/review_threads` and `POST …/ccr/comments/{comment id}/resolve|unresolve`.
Either way it prints the CCR shape, a thread named by the REST ids of its review comments:

  python3 gh_rest.py review-threads <PR> [--repo R]                 # [{"resolved", "outdated", "path", "line", "comment_ids"}]
  python3 gh_rest.py review-threads <PR> [--repo R] --resolve <comment id>     # {"comment_ids", "resolved"}
  python3 gh_rest.py review-threads <PR> [--repo R] --unresolve <comment id>

`--search` lists every issue page by page and keeps those whose title or body holds every term,
ignoring case, the title alone with `in:title`; any other `key:value` qualifier is refused.

`gh_rest.py workflow run FILE --proof N [--repo R] [--ref B]` dispatches N proof runs, each in its
own concurrency group, and refuses a workflow whose group does not read `inputs.proof` (#2747).

A GET through `Rest.call` with the real `gh` is conditional (#1100): its `ETag` and body are kept per
URL under `~/.cache/skd/gh/` (`BENCH_GH_CACHE_DIR`), the next read sends `If-None-Match`, and a `304`,
which GitHub does not count against the REST budget, returns the kept body. `BENCH_GH_CACHE=off`, or a
test's stand-in `gh` (a `#!` script, not the compiled CLI), turns it off. Writes are never cached, and
a write drops every kept read of its resource (the path before `?`), so the next read is a full one
(#1479). One folder per machine serves every lane and session. With the store on, `run()` answers a
`run list` or `run view` form above through it before trying `gh`, which sends no ETag: the polls of
`ci_result.py` then cost nothing while CI is unchanged (#1479); any other form of them still runs `gh`.

A write through `Rest.call` that meets a 5xx, a timeout or an empty reply is tried twice more, after
jittered waits of about 1 and 3 s, each after asking GitHub whether the last try landed after all (#2054).
A 401, 403, 404 or 422 is never tried again, except one 401 with the App's token, tried once with a
fresh one, in `Rest.call`, a conditional GET and `run()` alike (`fresh_on_401`, #2245). A write that still fails goes to the local outbox (`outbox.py`) and raises `Queued`. A
`gh issue edit`, `comment` or `close` whose GraphQL call met a 5xx is answered through REST, and a
`gh api` write is tried again the same way.
"""

from __future__ import annotations

import contextlib
import datetime
import functools
import hashlib
import json
import os
import random
import re
import subprocess
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import quote as url_quote

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when loaded by its path
import session_env  # noqa: E402  the one reader of the session's environment (#1223)
import outbox  # noqa: E402  the failed writes kept through a GitHub incident (#2054)
import readback  # noqa: E402  the body comparison a landed-write check shares with publish.py

REFUSAL = "GitHub GraphQL is not available from Claude Code sessions"
# gh 2.89 (the cloud image's) does not know `blockedBy` or `parent` and rejects them before any request (#971).
UNKNOWN_FIELD = re.compile(r'Unknown JSON field: "(\w+)"')
PER_PAGE = 100
READERS = 8  # parallel `gh api` reads in one listing, kept low for the rate limit
EITHER = re.compile(r'in:title (?P<word>[^\s:"]+)|label:(?:"(?P<quoted>[^"]+)"|(?P<label>[^\s"]+))')  # one clause of an OR search (#3505)
STATE_REASONS = {"completed": "completed", "not planned": "not_planned", "duplicate": "duplicate"}
SUPPORTED_FIELDS = {
    "number", "title", "body", "url", "state", "stateReason", "createdAt", "updatedAt", "closedAt",
    "labels", "author", "assignees", "milestone", "comments", "blockedBy", "blocking", "parent", "id",
    "subIssues", "subIssuesSummary", "closedByPullRequestsReferences", "issueType",
}

PR_FIELDS = {"number", "title", "body", "url", "state", "headRefName", "headRefOid", "baseRefName", "createdAt",
             "updatedAt", "author", "comments", "isDraft", "mergeable", "mergeStateStatus", "mergedAt", "mergeCommit",
             "baseRefOid", "isCrossRepository", "labels", "files", "commits", "latestReviews", "reviewDecision",
             "closingIssuesReferences"}
# Only the single pull request's payload has these; a `pr list` item reads it when one is asked (#1511).
FULL_PULL_FIELDS = {"mergeable", "mergeStateStatus"}
MERGEABLE = {True: "MERGEABLE", False: "CONFLICTING", None: "UNKNOWN"}
# GitHub's closing keywords before an issue: #N, owner/repo#N or the issue's URL (#1511).
CLOSING = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+(?:(?:https://github\.com/)?"
                     r"([\w.-]+/[\w.-]+)(?:#|/issues/)|#)(\d+)\b", re.IGNORECASE)
CHECK_FIELDS = {"name", "state", "bucket", "link", "startedAt", "completedAt", "description"}
# gh pr checks' bucket for a check run's conclusion; no conclusion yet is pending.
BUCKETS = {"success": "pass", "neutral": "pass", "skipped": "skipping", "cancelled": "cancel",
           "failure": "fail", "timed_out": "fail", "action_required": "fail", "startup_failure": "fail", "stale": "fail"}
RUN_FIELDS = {"databaseId", "workflowName", "status", "conclusion", "url", "headSha", "event", "displayTitle",
              "createdAt", "updatedAt", "jobs"}

Runner = Callable[..., subprocess.CompletedProcess]


class Unsupported(Exception):
    """The command has no REST form here; the original refusal stands."""


class Failed(Exception):
    """A REST call failed; its message is what `gh` printed."""


class RateLimited(Failed):
    """A REST call GitHub refused because the API budget is spent (#1215)."""


class Queued(Failed):
    """A write that failed through its retries and waits in the local outbox (#2054)."""


# A 5xx, a timeout or an empty reply is GitHub having an incident, and a write is tried again; a 401,
# 403, 404 or 422 is an answer, never tried again blindly (#2054). A stale App token also shows as
# «unexpected end of JSON input», so that retry takes a fresh token first.
TRANSIENT = re.compile(r"HTTP 5\d\d|\b5\d\d (?:Bad Gateway|Service Unavailable|Gateway Timeout|Internal Server Error)"
                       r"|timed out|\btimeout\b|unexpected end of JSON input|unexpected EOF|empty reply"
                       r"|connection reset", re.IGNORECASE)
EMPTY_REPLY = re.compile(r"unexpected end of JSON input", re.IGNORECASE)
REQUEST_ID = re.compile(r"^x-github-request-id:\s*(\S+)", re.IGNORECASE | re.MULTILINE)
ACCEPTED = re.compile(r"^x-accepted-github-permissions:[ \t]*(.*?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
ANSWERED = re.compile(r"HTTP (?:401|403|404|422)\b")
UNAUTHORIZED = re.compile(r"HTTP 401\b")
RETRY_WAITS = (1.0, 3.0)  # seconds before the second and the third try, each stretched by up to half again
STALE_TOKEN = "the GitHub token is stale or revoked: refresh it (nothing was retried blindly)"
GRAPHQL_WRITES = {("issue", "edit"), ("issue", "comment"), ("issue", "close")}  # REST answers them (#2054)


def transient(detail: str) -> bool:
    return bool(TRANSIENT.search(detail or "")) and not ANSWERED.search(detail or "")


def pause(seconds: float) -> None:
    """A retry's wait, jittered so lanes that failed together do not retry together; a test patches it."""
    time.sleep(seconds * (1 + random.random() / 2))


def output_of(result: subprocess.CompletedProcess) -> str:
    return f"{result.stderr or ''}{result.stdout or ''}"


def api_write(args: list[str]) -> bool:
    """Whether `gh <args>` is a `gh api` write: a method other than GET or HEAD, or a body with none named."""
    if args[:1] != ["api"]:
        return False
    method, body, words = None, False, iter(args[1:])
    for word in words:
        if word in ("-X", "--method"):
            method = next(words, "")
        elif word in API_BODY:
            body = True
            next(words, None)
        elif word in API_VALUED:
            next(words, None)
    return (method.upper() not in READS) if method is not None else body


# The exit codes every Skill Deck script that talks to GitHub shares: references/exit-codes.md (#1215).
DONE = 0
REFUSED = 1
ERROR = 2
RATE_LIMITED = 3
STOP = 4
UNREADABLE = 5
NOT_FOUND = 127  # a shell's exit for a program that is not installed
RATE_LIMIT_TEXT = re.compile(r"rate limit exceeded|API rate limit|secondary rate limit|HTTP 429", re.IGNORECASE)


def rate_limit_reset(message, runner=None) -> str:
    """The UTC time the REST budget resets, when `message` (a RateLimited, or the text `gh` printed)
    is GitHub's rate-limit refusal; else "". Reading `rate_limit` costs no budget."""
    if not isinstance(message, RateLimited) and not RATE_LIMIT_TEXT.search(str(message or "")):
        return ""
    found = subprocess.run(["gh", "api", "rate_limit", "--jq", ".resources.core.reset"], capture_output=True,
                           text=True, check=False, env=gh_env()) if runner is None else runner()
    epoch = (found.stdout or "").strip()
    if not epoch.isdigit():
        return "unknown"
    return datetime.datetime.fromtimestamp(int(epoch), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rate_limited(error, prog: str, runner=None) -> int | None:
    """RATE_LIMITED, after the one line that names the reset, when `error` (an exception or the text
    `gh` printed) is GitHub's rate-limit refusal; else None, and the caller keeps its own code."""
    reset = rate_limit_reset(error, runner)
    if not reset:
        return None
    print(f"rate-limited\treset {reset}\t{prog}: run the same command again after it", flush=True)
    return RATE_LIMITED


def failure(detail: str, path: str) -> Failed:
    """The exception for a failed `gh api` call: RateLimited when GitHub refused it for the budget."""
    message = scope_hint(detail.splitlines()[-1]) if detail else f"gh api {path} failed"
    if UNAUTHORIZED.search(detail):
        message += f" ({STALE_TOKEN})"
    return (RateLimited if RATE_LIMIT_TEXT.search(detail) else Failed)(message)


NOT_RESOLVED = re.compile(r"Could not resolve to an issue or pull request with the number of \d+")


def refused(result: subprocess.CompletedProcess) -> bool:
    """The proxy's GraphQL refusal, or an older `gh` rejecting a field the REST shape has (#971)."""
    if result.returncode == 0:
        return False
    output = f"{result.stderr or ''}{result.stdout or ''}"
    unknown = UNKNOWN_FIELD.search(output)
    # GraphQL does not follow an issue moved to another repository; REST's GET of the issue does (#2571).
    return REFUSAL in output or bool(NOT_RESOLVED.search(output)) or bool(unknown and unknown.group(1) in SUPPORTED_FIELDS | PR_FIELDS | RUN_FIELDS | CHECK_FIELDS)


# GitHub answers a write under a repository's old name with HTTP 307, which `gh api` does not follow (#705).
# Old name -> name today; the old name stays mapped while any checkout or record still holds it (#1180, #1578).
RENAMED = {"martonpaulo/skill-deck": "martonpaulo/workbench", "martonpaulo/supernote-tools": "martonpaulo/ink-tools"}


# Old name -> name today that GitHub reported in this process, for a rename the map above lacks (#1582).
RESOLVED: dict[str, str] = {}
# (repository lowercase, number) -> (repository, number) of an issue moved to another repository, kept for the
# process: GitHub follows the move on `GET repos/R/issues/N`, never on its comments or writes (#2535).
MOVED_ISSUES: dict[tuple[str, int], tuple[str, int]] = {}
ISSUE_PATH = re.compile(r"repos/([^/?]+/[^/?]+)/issues/(\d+)(?=[/?]|$)(?P<below>.*)", re.DOTALL)

# A write's HTTP 307: GitHub moved the repository, and `gh api` does not follow it for a write.
MOVED = re.compile(r"\bHTTP 307\b")


# OWNER/NAME as a script's --repo takes it, and a GitHub remote URL's two parts (#1220).
REPOSITORY_NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
ORIGIN = re.compile(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def origin_name(url: str) -> str | None:
    """OWNER/NAME of a GitHub remote URL under its name today, or None for any other URL."""
    match = ORIGIN.search((url or "").strip())
    return current_repo(f"{match.group(1)}/{match.group(2)}") if match else None


def noreply_address(checkout: Path, rest: "Rest | None" = None) -> str:
    """The GitHub no-reply address of the account that owns CHECKOUT's origin, `<id>+<login>@users.noreply.github.com`:
    the commit address of a cloud session where a contact address is recorded (owner D492 B, #2851), since
    GitHub refuses a push that would publish an address the account keeps private (GH007). Raises Failed
    when the origin is not on GitHub or the account cannot be read."""
    url = subprocess.run(["git", "-C", str(checkout), "remote", "get-url", "origin"],
                         capture_output=True, text=True, check=False).stdout
    repo = origin_name(url)
    if not repo:
        raise Failed("origin is not a GitHub repository, so it has no owner account")
    # The repository's own `owner`, never `users/<login>`: a cloud session's proxy answers only
    # repository-scoped paths and refuses `users/...` with HTTP 403 (#2851).
    user = ((rest or Rest(default_runner)).call("GET", "repos/" + repo) or {}).get("owner") or {}
    if not user.get("id") or not user.get("login"):
        raise Failed("GitHub returned no owner id and login for %s" % repo)
    return "%s+%s@users.noreply.github.com" % (user["id"], user["login"])


def current_repo(repo: str) -> str:
    """The repository's name today, for a caller that still holds an old one: one GitHub reported in
    this process first, then the fixed map, the offline answer (#1582)."""
    return RESOLVED.get(repo.lower()) or RENAMED.get(repo.lower(), repo)


def resolve_moved(path: str, runner) -> str | None:
    """`path` under the name GitHub reports today, after a write to it was answered with HTTP 307.

    A GET follows the redirect, so `GET repos/OWNER/NAME` answers the current `full_name`; the name
    path, never the numeric id a cloud proxy refuses (#1199). Kept for the process; None when the
    name is unchanged or the lookup fails (#1582)."""
    match = re.fullmatch(r"repos/([^/?]+/[^/?]+)(.*)", path, re.DOTALL)
    if not match:
        return None
    result = runner(["gh", "api", "--method", "GET", f"repos/{match.group(1)}"], input=None)
    try:
        name = (json.loads(result.stdout or "{}") or {}).get("full_name") if result.returncode == 0 else None
    except ValueError:
        name = None
    if not isinstance(name, str) or "/" not in name or name.lower() == match.group(1).lower():
        return None
    RESOLVED[match.group(1).lower()] = name
    return f"repos/{name}{match.group(2)}"


# A GitHub App installation token's answer for an endpoint its permissions do not cover, such as `/user` or
# a repository's Actions runs (#1404).
INTEGRATION_REFUSAL = "Resource not accessible by integration"

# A cloud session's proxy refuses a repository its routine does not list, and a numeric path that a
# redirect from an old name resolves to (#1199, #1208). The second is matched in two parts: the proxy
# put `(repositories/{id}/...)` between them in 2026-11 (#1578).
SCOPE_REFUSALS = ("GitHub access to this repository is not enabled for this session",
                  "Numeric-ID repository paths")


def scope_hint(text: str) -> str:
    """`text`, with the line that names the fix when it is the cloud proxy's repository refusal."""
    if not any(refusal in text for refusal in SCOPE_REFUSALS):
        return text
    names = ", ".join(f"`add_repo {new}` (renamed from {old})" for old, new in RENAMED.items())
    return (f"{text.rstrip()}\nfix: this cloud session's GitHub scope lacks the repository; attach it with "
            f"`add_repo OWNER/NAME` ({names}), and list it in the routine's repositories (#1208)")


def current_path(path: str) -> str:
    """A `repos/OWNER/NAME/...` REST path under the repository's name today (#1180), and under a moved
    issue's new repository and number once this process saw the move (#2535)."""
    issue = ISSUE_PATH.fullmatch(path)
    home = MOVED_ISSUES.get((current_repo(issue.group(1)).lower(), int(issue.group(2)))) if issue else None
    if home:
        return f"repos/{home[0]}/issues/{home[1]}{issue.group('below')}"
    match = re.fullmatch(r"repos/([^/?]+/[^/?]+)(.*)", path, re.DOTALL)
    return f"repos/{current_repo(match.group(1))}{match.group(2)}" if match else path


def resolve_moved_issue(path: str, runner) -> str | None:
    """`path` under the repository and number of the issue it names today, after it was answered HTTP 404.

    Only a path below an issue (its comments, labels, sub-issues) is looked up, with one GET of the issue,
    which GitHub follows to its new home; kept for the process. None when the issue did not move or the
    lookup fails, so the 404 stands (#2535)."""
    comment = re.fullmatch(r"repos/([^/?]+/[^/?]+)/issues/comments/(\d+.*)", path, re.DOTALL)
    if comment:  # a comment by its id lives in its issue's home: the home of a move this process saw
        # shortcut: tries the first home only; look up the comment's issue if one process ever moves two issues
        homes = [home for (old, _number), (home, _new) in MOVED_ISSUES.items() if old == current_repo(comment.group(1)).lower()]
        return f"repos/{homes[0]}/issues/comments/{comment.group(2)}" if homes else None
    issue = ISSUE_PATH.fullmatch(path)
    if not issue or not issue.group("below").startswith("/"):
        return None
    repo, number = current_repo(issue.group(1)), int(issue.group(2))
    result = runner(["gh", "api", "--method", "GET", f"repos/{repo}/issues/{number}"], input=None)
    try:
        item = (json.loads(result.stdout or "{}") or {}) if result.returncode == 0 else {}
    except ValueError:
        item = {}
    home = note_home(repo, number, item)
    return f"repos/{home[0]}/issues/{home[1]}{issue.group('below')}" if home else None


def note_home(repo: str, number: int, item: dict) -> tuple[str, int] | None:
    """(repository, number) of issue `repo#number` when GitHub answered its GET from another home, kept for the
    process so every later call on it goes there through `current_path`; None when it did not move (#2535, #2571)."""
    found = re.search(r"/repos/([^/]+/[^/]+)$", str((item or {}).get("repository_url") or ""))
    if not found or not isinstance(item.get("number"), int):
        return None
    home = (found.group(1), item["number"])
    if (home[0].lower(), home[1]) == (current_repo(repo).lower(), number):
        return None
    MOVED_ISSUES[(current_repo(repo).lower(), number)] = home
    return home


# An agent session on the owner's computers reaches GitHub as the `workbench-agent-bot` App, with a REST budget apart from
# the owner's (#1116 D31 A, #1688): `gh_env` sets `GH_TOKEN` to the App's installation token and
# marks it with IDENTITY, so the calls below, which the App cannot make, fall back to the owner.
IDENTITY = "BENCH_GH_IDENTITY"
APP = "app"
# The one list of the calls the App's token cannot make: each answered HTTP 403 "Resource not
# accessible by integration" with the App token on 2026-11-23 and 2026-11-24 (#1688). The App holds
# `contents`, `issues` and `pull_requests` (docs/security.md) and, since owner D150 A, read-only
# `actions` and `checks`; not `statuses`, `administration`, secrets or the user's own resources.
# These run on the owner's `gh` login, by name; reads stay cheap through the conditional store (#1479).
OWNER_ONLY_TOP = ("user", "gists", "notifications")
OWNER_ONLY_REPO = ("actions/runners", "actions/permissions", "actions/secrets", "actions/variables",
                   "actions/organization-secrets", "actions/organization-variables", "hooks",
                   "commits/*/status", "commits/*/statuses", "statuses", "branches/*/protection", "environments",
                   "deployments", "pages", "dependabot", "code-scanning", "secret-scanning",
                   "vulnerability-alerts", "traffic")
# The App reads these but cannot write them (D150 A grants read only): a write runs on the owner's login.
OWNER_ONLY_WRITES = ("actions", "check-runs", "check-suites")
OWNER_ONLY_COMMANDS = (("run", "rerun"), ("run", "cancel"), ("run", "delete"), ("workflow", "run"),
                       ("workflow", "enable"), ("workflow", "disable"), ("cache", "delete"), ("pr", "checks"),
                       ("secret",), ("variable",), ("gist",))


def repo_paths(parts: tuple[str, ...], top: tuple[str, ...] = ()) -> re.Pattern:
    """A REST path under one of TOP, or under `repos/OWNER/NAME/` one of PARTS (`*` is one segment)."""
    return re.compile(
        r"^/?(?:" + "".join(f"{re.escape(name)}|" for name in top) + r"repos/[^/?]+/[^/?]+/(?:"
        + "|".join(re.escape(part).replace(r"\*", "[^/?]+") for part in parts) + r"))(?:[/?]|$)")


OWNER_ONLY_PATHS = repo_paths(OWNER_ONLY_REPO, OWNER_ONLY_TOP)
OWNER_ONLY_WRITE_PATHS = repo_paths(OWNER_ONLY_WRITES)
# The repository itself: a settings write (`publish.py description`'s PATCH) needs Administration, which
# the App lacks, so it runs on the owner's login; a read stays on the App (#2338).
OWNER_ONLY_REPO_WRITE = re.compile(r"^/?repos/[^/?]+/[^/?]+/?(?:\?|$)")
# `gh api` flags that take the next word as their value, so it is not the path.
API_VALUED = {"-X", "--method", "-H", "--header", "-f", "--raw-field", "-F", "--field", "-q", "--jq",
              "-t", "--template", "--input", "--hostname", "-p", "--preview", "--cache"}
API_BODY = {"-f", "--raw-field", "-F", "--field", "--input"}  # with no method named, gh api then POSTs
READS = {"GET", "HEAD"}
CLI_DIR = Path(__file__).resolve().parents[3] / "scripts" / "bench"  # the CLI folder, in this checkout
TOKEN_SCRIPT_DIR = CLI_DIR / "ops"  # gh_app_token.py, a job (#1230)
APP_TOKEN_SECONDS = 240  # a process reuses its token this long; gh_app_token.py keeps 300 in hand
_app_token: list = []  # [token, until] once minted in this process


def owner_only(args: list[str]) -> bool:
    """`gh ARGS` is a call the App cannot make (OWNER_ONLY_PATHS, a write to OWNER_ONLY_WRITE_PATHS or to
    the repository itself, OWNER_ONLY_COMMANDS)."""
    if not args:
        return False
    if args[0] != "api":
        return any(tuple(args[:len(command)]) == command for command in OWNER_ONLY_COMMANDS)
    path, method, body = None, None, False
    words = iter(args[1:])
    for word in words:
        if word in ("-X", "--method"):
            method = next(words, "")
        elif word.startswith("--method="):
            method = word.split("=", 1)[1]
        elif word.startswith("-X") and len(word) > 2:
            method = word[2:]
        elif word in API_VALUED:
            body = body or word in API_BODY
            next(words, None)
        elif path is None and not word.startswith("-"):
            path = word
    if path is None:
        return False
    write = (method.upper() not in READS) if method is not None else body
    return bool(OWNER_ONLY_PATHS.match(path)
                or (write and (OWNER_ONLY_WRITE_PATHS.match(path) or OWNER_ONLY_REPO_WRITE.match(path))))


def app_token() -> str | None:
    """The App's token from `scripts/bench/ops/gh_app_token.py` (cached in the password store), None when it cannot be had."""
    import time  # noqa: PLC0415  only a Mac agent session asks
    if _app_token and _app_token[1] > time.time():
        return _app_token[0]
    sys.path.insert(0, str(TOKEN_SCRIPT_DIR))
    try:
        import gh_app_token  # noqa: PLC0415
        found = gh_app_token.token()
    except Exception:  # noqa: BLE001  no checkout, key, network or Keychain: the owner's login stays
        return None
    _app_token[:] = [found, time.time() + APP_TOKEN_SECONDS]
    return found


WORKFLOWS = ".github/workflows/"  # the files a cloud session hands to a local computer (#1839, #3338); the App pushes them (#1843)


APP_TOKEN_PREFIX = "ghs_"  # a GitHub App installation token; the owner's login is `gho_` or `ghp_`


def owner_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment with the App's token dropped, so `gh` uses the owner's login: a `GH_TOKEN` IDENTITY
    marks, and an installation token in `GH_TOKEN` or `GITHUB_TOKEN` with no mark, as a rerun from a Mac
    session met (#2222). A token of the owner's own is kept."""
    env = dict(os.environ if environ is None else environ)
    if env.get(IDENTITY) == APP:
        env.pop("GH_TOKEN", None)
        env.pop(IDENTITY, None)
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if env.get(name, "").startswith(APP_TOKEN_PREFIX):
            env.pop(name)
    return env


SCOPE_ENV = "BENCH_GH_REPO"  # gh_app_token.SCOPE_ENV: a lane's one repository (#2327)


def rescope(repo: str) -> bool:
    """Make this process work on `repo` (#2424): a lane's App token scoped by SCOPE_ENV to another repository
    is dropped and SCOPE_ENV names `repo`, then `gh_env` mints the App's token for it, or leaves the lane's
    no-token marker (#2354), so every later `gh` call and `git push` reaches `repo`. A scope taken from a lane
    worktree's folder (`lane_scope`) is exchanged the same way. It changes `os.environ`,
    which the mint reads; any other environment, a token the owner set included, stays. True when it changed."""
    if os.environ.get(IDENTITY) != APP:
        return False
    scope = os.environ.get(SCOPE_ENV, "").strip() or lane_scope() or ""
    if not scope or scope.lower() == repo.lower():
        return False
    os.environ.pop("GH_TOKEN", None)
    os.environ.pop(IDENTITY, None)
    os.environ[SCOPE_ENV] = repo
    _app_token.clear()  # this process's cached token is the old scope's
    os.environ.update(gh_env())
    return True


@contextlib.contextmanager
def kept_scope():
    """Run the block, then give this process back the token and scope it had (#3507): a `publish.main` run in
    this process rescopes it to the repository it posts on, and a landing's later fetch and push must keep
    the checkout's token."""
    names = ("GH_TOKEN", IDENTITY, SCOPE_ENV)
    saved, cached = {name: os.environ.get(name) for name in names}, list(_app_token)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        _app_token[:] = cached


REACH_ENV = "BENCH_GH_ISSUE_REPO"  # the other repository a landing's issues live in, set by land.py (#3507)
_reach_tokens: dict[str, list] = {}  # {repository: [token, until]} minted for REACH_ENV in this process


def names_repo(args: list[str], repo: str) -> bool:
    """`gh ARGS` names `repo` (`repos/OWNER/NAME/...`, `--repo OWNER/NAME`, `repo:OWNER/NAME`), never a longer
    name it begins."""
    return bool(re.search(r"(?<![\w.-])%s(?![\w.-])" % re.escape(repo), " ".join(args), re.IGNORECASE))


def reach_token(env: dict[str, str], args: list[str]) -> str | None:
    """The App's token for REACH_ENV's repository when `gh ARGS` names it and the lane's scope is another
    (#3507): a lane landing that repository's issue from its code's checkout claims, reads and posts there,
    while every other call, its fetch and push included, keeps the checkout's token. None otherwise, or when
    the mint fails, so the call goes as before.

    shortcut: a call that names the repository only in its stdin body keeps the checkout's token; read the
    body too when one is met."""
    home = env.get(REACH_ENV, "").strip()
    scope = env.get(SCOPE_ENV, "").strip() or lane_scope() or ""
    if not home or not scope or scope.lower() == home.lower() or not names_repo(args, home):
        return None
    held = _reach_tokens.get(home.lower())
    if held and held[1] > time.time():
        return held[0]
    found = mint_for(home)
    if found:
        _reach_tokens[home.lower()] = [found, time.time() + APP_TOKEN_SECONDS]
    return found


def mint_for(repo: str) -> str | None:
    """The App's lane token for `repo` and the Inbox, as a lane scoped there mints it; None when it cannot be had."""
    sys.path.insert(0, str(TOKEN_SCRIPT_DIR))
    try:
        import gh_app_token  # noqa: PLC0415
        return gh_app_token.token(repos=[repo, f"{repo.split('/')[0]}/{gh_app_token.INBOX_REPO}"],
                                  permissions=gh_app_token.LANE_PERMISSIONS)
    except Exception:  # noqa: BLE001  no checkout, key, network or store: the call keeps the checkout's token
        return None


def gh_env(environ: dict[str, str] | None = None, args: list[str] | None = None) -> dict[str, str]:
    """The environment every Skill Deck script runs `gh` with (#918), for `gh ARGS` when given.

    In a Claude Code cloud session both `GH_TOKEN` and `GITHUB_TOKEN` hold placeholders the proxy
    replaces; `gh` takes `GH_TOKEN` first. A cloud session found `GH_TOKEN` failing and
    `GITHUB_TOKEN` working, so `GH_TOKEN` is dropped there. `GITHUB_TOKEN` is kept: without both,
    `gh` has no credential.

    On a computer that acts as the App (`acts_as_app`: a Mac, or a Linux computer whose keyring holds the App's
    key), in a process a Claude Code session spawned and with no `GH_TOKEN` of its own, it sets
    `GH_TOKEN` to the App's token and IDENTITY to `app` (#1688); for an owner-only call (`owner_only`)
    it drops a `GH_TOKEN` IDENTITY marks, so `gh` uses the owner's login; any other call replaces
    that token with the one valid now, as a long command outlives the hour (#1911); an App token with no
    mark counts as marked, as `owner_env` reads it (#1688). Under a lane's scope a
    failed mint leaves `gh_app_token.LANE_GH_VALUE`, never the owner's login (#2354). A `GH_TOKEN` the owner set
    is never changed. Anywhere else, the owner's own terminal included, the environment is unchanged.
    """
    env = dict(os.environ if environ is None else environ)
    if session_env.is_cloud(env):
        if env.get("HTTPS_PROXY") and env.get("GITHUB_TOKEN"):
            env.pop("GH_TOKEN", None)
        return env
    if args is not None and owner_only(args):
        return owner_env(env)
    as_app = session_env.is_agent(env) and acts_as_app(sys.platform)
    if env.get("GH_TOKEN", "").startswith(APP_TOKEN_PREFIX) and as_app:
        env[IDENTITY] = APP  # an inherited App token with no mark is the App's, never the owner's (#1688)
    if env.get(IDENTITY) == APP and as_app:
        # The App's token the session exported at the command's start lives one hour; a long command
        # outlives it, so each call takes the one valid now (#1911).
        found = app_token()
        if found:
            env["GH_TOKEN"] = found
    elif not env.get("GH_TOKEN") and as_app:
        found = app_token()
        if found:
            env.update({"GH_TOKEN": found, IDENTITY: APP})
        elif marker := lane_no_token():
            env.update({"GH_TOKEN": marker, IDENTITY: APP})
    if args is not None and env.get(IDENTITY) == APP and as_app:
        reached = reach_token(env, args)  # a landing's issue in another repository (#3507)
        if reached:
            env["GH_TOKEN"] = reached
    return env


@functools.cache
def acts_as_app(platform: str) -> bool:
    """`gh_app_token.acts_as_app` for this computer, asked once per process (#3030): a Mac needs no question."""
    if platform != "linux":
        return platform == "darwin"
    sys.path.insert(0, str(TOKEN_SCRIPT_DIR))
    try:
        import gh_app_token  # noqa: PLC0415
        return gh_app_token.acts_as_app(platform)
    except Exception:  # noqa: BLE001  no checkout of the script: this computer keeps its own login
        return False


def lane_scope() -> str | None:
    """The lane's repository (`gh_app_token.lane_scope`); None outside a lane or without the script."""
    sys.path.insert(0, str(TOKEN_SCRIPT_DIR))
    try:
        import gh_app_token  # noqa: PLC0415
        return gh_app_token.lane_scope()
    except Exception:  # noqa: BLE001  no checkout of the script: no lane, as before
        return None


def lane_no_token() -> str | None:
    """`gh_app_token.LANE_GH_VALUE` when a lane's scope applies, so a failed lane mint never falls back to the
    owner's login (#2354); None outside a lane or without the script."""
    if not lane_scope():
        return None
    import gh_app_token  # noqa: PLC0415  importable: lane_scope found it
    return gh_app_token.LANE_GH_VALUE


def lane_refused(detail: str, command: list[str], stdin: str | None, runner: Runner, head: str | None = None) -> str:
    """`detail`, naming the lane's scope and the permission GitHub asks for in `X-Accepted-GitHub-Permissions`
    when a lane-scoped token met GitHub's refusal (#2354). A `gh api` call sent without `-i` is sent once more
    with it to read that header: GitHub refused it, so nothing landed."""
    if INTEGRATION_REFUSAL not in detail:
        return detail
    scope = lane_scope()
    if not scope:
        return detail
    if head is None and command[1:2] == ["api"]:
        again = runner([command[0], "api", "-i", *command[2:]], input=stdin)
        head = (again.stdout or "").replace("\r\n", "\n").partition("\n\n")[0]
    match = ACCEPTED.search(head or "")
    wanted = match.group(1) if match and match.group(1) else "a permission GitHub did not name"
    return f"{detail.rstrip()} (lane scope {scope} and the Inbox; GitHub asks for {wanted}, #2354)"


def default_runner(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """The command's result; a program this machine lacks is exit NOT_FOUND with one line, as a shell gives it, so
    a caller's own `Failed` line names it and the rest of its work goes on (#3055)."""
    kwargs.setdefault("env", gh_env(args=command[1:] if command[:1] == ["gh"] else None))
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False, **kwargs)
    except FileNotFoundError as error:
        if error.filename != command[0]:  # a missing `cwd` is the caller's mistake, not a missing program
            raise
        return subprocess.CompletedProcess(command, NOT_FOUND, "", f"no `{command[0]}` command on this machine")


def holds_app() -> bool:
    """Whether this process speaks as the App: marked so, or holding an inherited App token with no mark,
    as `gh_env` reads it (#1688, #2245)."""
    return os.environ.get(IDENTITY) == APP or os.environ.get("GH_TOKEN", "").startswith(APP_TOKEN_PREFIX)


def fresh_on_401(runner: Runner, command: list[str], stdin: str | None) -> subprocess.CompletedProcess:
    """`runner(command)`, sent once more with a fresh App token when it met a 401 with the App's token:
    a long `land.py finish` outlives the token it minted or inherited (#2054, #2245). An inherited App token
    with no IDENTITY mark counts as the App's, as `gh_env` reads it (#1688)."""
    result = runner(command, input=stdin)
    if result.returncode != 0 and UNAUTHORIZED.search(output_of(result)) and holds_app():
        _app_token.clear()
        _reach_tokens.clear()
        result = runner(command, input=stdin)
    return result


def with_ref(args: list[str], runner: Runner) -> list[str]:
    """`gh workflow run` with `--ref` added when it has none: gh reads the default branch through
    GraphQL, which a cloud session refuses, so it is read here through REST (#2518)."""
    if tuple(args[:2]) != ("workflow", "run") or any(arg in ("--ref", "-r") or arg.startswith("--ref=") for arg in args):
        return args
    repo = next((args[index + 1] for index, arg in enumerate(args[:-1]) if arg in ("--repo", "-R")), None)
    repo = repo or next((arg.split("=", 1)[1] for arg in args if arg.startswith("--repo=")), None)
    rest = Rest(runner, cache=None)
    branch = (rest.call("GET", f"repos/{repo or rest.repository()}") or {}).get("default_branch")
    return [*args, "--ref", branch] if branch else args


PROOF_GROUP = re.compile(r"^\s*group:.*\binputs\.proof\b", re.MULTILINE)
PROOF_INPUT = re.compile(r"^\s+proof:\s*$", re.MULTILINE)


def proof_runs(args: list[str], runner: Runner) -> subprocess.CompletedProcess:
    """`workflow run FILE --proof N`: N dispatches of one workflow, each with its own `proof` input, so
    a concurrency group that adds `inputs.proof` keeps every run; one group would cancel all but one,
    queued runs included, whatever `cancel-in-progress` says (#2747). Refused before any dispatch when
    the workflow's group does not read the input. Prints one `proof<TAB>VALUE` line per run."""
    index = args.index("--proof")
    count = args[index + 1] if index + 1 < len(args) else ""
    args = args[:index] + args[index + 2:]
    if not count.isdigit() or int(count) < 1:
        raise Failed("--proof takes a run count, such as --proof 10")
    workflow = args[2] if len(args) > 2 else ""
    if not workflow.endswith((".yml", ".yaml")):
        raise Failed("--proof needs the workflow's file name, such as validate.yml")
    ref = args[args.index("--ref") + 1]
    repo = next((args[i + 1] for i, arg in enumerate(args[:-1]) if arg in ("--repo", "-R")), None)
    rest = Rest(runner, cache=None)
    found = rest.call("GET", f"repos/{repo or rest.repository()}/contents/.github/workflows/{workflow}?ref={url_quote(ref, safe='')}")
    import base64  # noqa: PLC0415  only a proof reads a file
    text = base64.b64decode((found or {}).get("content") or "").decode("utf-8", "replace")
    if not (PROOF_GROUP.search(text) and PROOF_INPUT.search(text)):
        raise Failed(f"{workflow}: proof runs would cancel each other; declare a workflow_dispatch input `proof` and add "
                     "`${{ inputs.proof }}` to the concurrency group (bench-setup ci-pipelines.md, #2747)")
    stamp = time.strftime("%Y%m%dT%H%M%S")
    lines = []
    for number in range(1, int(count) + 1):
        value = f"{stamp}-{number}"
        result = fresh_on_401(runner, ["gh", *args, "-f", f"proof={value}"], None)
        if result.returncode != 0:
            raise Failed(f"proof run {number} of {count} was not dispatched: {output_of(result).strip()}")
        lines.append(f"proof\t{value}\n")
    return subprocess.CompletedProcess(["gh", *args], 0, "".join(lines), "")


def run(args: list[str], *, stdin: str | None = None, runner: Runner | None = None) -> subprocess.CompletedProcess:
    """`gh <args>`, or its REST answer when GraphQL is refused. Never raises for a gh failure."""
    runner = runner or default_runner
    try:
        args = with_ref(list(args), runner)
        if tuple(args[:2]) == ("workflow", "run") and "--proof" in args:
            return proof_runs(args, runner)
    except Failed as error:
        return subprocess.CompletedProcess(["gh", *args], 1, "", f"{error}\n")
    cache = cache_dir()
    if cache is not None and tuple(args[:2]) in CONDITIONAL:
        # `gh run list` and `run view` read REST already, and are never conditional: two billed calls
        # a read, each poll of ci_result.py. The same answer through the store is a 304 while CI is
        # unchanged (#1479).
        try:
            return subprocess.CompletedProcess(["gh", *args], 0, Rest(runner, cache=cache).answer(list(args), stdin), "")
        except Unsupported:
            pass
        except Failed as error:
            return subprocess.CompletedProcess(["gh", *args], 1, "", f"{error}\n")
    result = fresh_on_401(runner, ["gh", *args], stdin)
    if result.returncode != 0 and api_write(args) and transient(output_of(result)):
        # shortcut: a `gh api` write is retried with no landed check; its forms here (dependencies,
        # sub-issues) answer 422 when they already landed. Move it to Rest.call when one is not.
        for wait in RETRY_WAITS:
            pause(wait)
            result = runner(["gh", *args], input=stdin)
            if result.returncode == 0 or not transient(output_of(result)):
                break
    if result.returncode != 0:
        result.stderr = lane_refused(scope_hint(result.stderr or ""), ["gh", *args], stdin, runner)
    graphql_down = tuple(args[:2]) in GRAPHQL_WRITES and result.returncode != 0 and transient(output_of(result))
    if not refused(result) and not graphql_down:
        return result
    try:
        output = Rest(runner).answer(list(args), stdin)
    except Unsupported:
        return result
    except Failed as error:
        return subprocess.CompletedProcess(["gh", *args], 1, "", f"{error}\n")
    answered = subprocess.CompletedProcess(["gh", *args], 0, output, "")
    answered.rest = True  # a caller that must say a field was derived reads it (#1511)
    return answered


REAL_GH: dict[str, bool] = {}


def real_gh() -> bool:
    """Whether the `gh` on PATH is GitHub's CLI, a compiled binary; a test's stand-in is a script
    (`#!`). Read once per path, with nothing executed (#1100)."""
    import shutil  # noqa: PLC0415  only the cache asks
    found = shutil.which("gh") or ""
    if found not in REAL_GH:
        try:
            with open(found, "rb") as handle:
                REAL_GH[found] = bool(found) and handle.read(2) != b"#!"
        except OSError:
            REAL_GH[found] = False
    return REAL_GH[found]


def cache_dir() -> Path | None:
    """Where GET answers are kept with their ETag (#1100), or None when `BENCH_GH_CACHE=off`."""
    # Only the real gh answers `gh api -i`; a test's stand-in answers plain JSON (#1100).
    if os.environ.get("BENCH_GH_CACHE", "on") == "off" or not real_gh():
        return None
    named = os.environ.get("BENCH_GH_CACHE_DIR")
    if named:
        return Path(named)
    skd = str(CLI_DIR)  # scripts/bench, where state_home.py is
    if skd not in sys.path:
        sys.path.append(skd)
    import state_home  # noqa: PLC0415  the per-user roots (#1670)
    return state_home.cache() / "gh"


# The forms `run()` answers through the store first: gh reads them over REST anyway, so this moves no
# read off the GraphQL budget; `issue` and `pr` reads stay gh's, on GraphQL (#1479).
CONDITIONAL = {("run", "list"), ("run", "view")}
RESOURCE_DIGITS = 16  # the resource part of a stored GET's name; the full path's digest follows it (#1479)


class Rest:
    def __init__(self, runner: Runner, cache: Path | None | bool = None, outbox_dir: Path | None | bool = None):
        self.runner = runner
        # A write that fails through its retries is kept in the outbox, unless a caller or BENCH_GH_OUTBOX=off
        # says no (#2054); the folder is read only then, so a plain read never needs state_home.
        self.outbox_dir = outbox_dir
        # A GET is conditional (If-None-Match) with the real gh only, unless a test passes a folder: a
        # 304 costs no REST budget, and the budget ran out three times on 2026-11-08 (#1100).
        self.cache = cache if isinstance(cache, Path) else (cache_dir() if runner is default_runner and cache is not False else None)

    # --- transport ---------------------------------------------------------------------------

    def entry(self, path: str) -> Path:
        """The stored answer of a GET of `path`, named by its resource (the path before `?`) first, so a
        write to that resource finds every query of it (#1479)."""
        resource = hashlib.sha256(path.split("?", 1)[0].encode()).hexdigest()[:RESOURCE_DIGITS]
        return self.cache / ("%s-%s.json" % (resource, hashlib.sha256(path.encode()).hexdigest()))

    def forget(self, path: str) -> None:
        """Drop every stored GET of the resource a write changes: GitHub may answer a read right after a
        write with the old ETag for a moment, and a 304 then would serve the old body (#1479)."""
        prefix = self.entry(path).name.split("-", 1)[0] + "-"
        for kept in self.cache.glob(prefix + "*.json"):
            kept.unlink(missing_ok=True)

    def cached_get(self, path: str, missing_ok: bool):
        """A GET sent with the ETag of its last answer; a 304 returns that answer, at no budget."""
        key = self.entry(path)
        try:
            kept = json.loads(key.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = None
        command = ["gh", "api", "-i", "--method", "GET", path]
        if kept and kept.get("etag"):
            command += ["-H", f"If-None-Match: {kept['etag']}"]
        result = fresh_on_401(self.runner, command, None)
        head, _, body = (result.stdout or "").replace("\r\n", "\n").partition("\n\n")
        status = head.split()[1] if head.startswith("HTTP/") and len(head.split()) > 1 else ""
        if status == "304" and kept is not None:
            return kept["body"]
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            moved = resolve_moved_issue(path, self.runner) if "HTTP 404" in f"{detail}\n{head}" else None
            if moved:  # an issue moved to another repository: its comments live there now (#2535)
                return self.cached_get(moved, missing_ok)
            if missing_ok and "HTTP 404" in detail:
                return None
            raise failure(lane_refused(detail, command, None, self.runner, head), path)
        answer = json.loads(body) if body.strip() else None
        etag = next((line.split(":", 1)[1].strip() for line in head.splitlines() if line.lower().startswith("etag:")), "")
        if etag:
            self.cache.mkdir(parents=True, exist_ok=True)
            key.write_text(json.dumps({"etag": etag, "body": answer}), encoding="utf-8")
        return answer

    def send(self, command: list[str], stdin: str | None) -> subprocess.CompletedProcess:
        """One `gh api` call; a write goes with `-i`, so a reply with an empty body fails as «HTTP 502 with
        an empty body», never gh's «unexpected end of JSON input» (#2053), and a failed write names GitHub's
        `X-GitHub-Request-Id`, which tells its support one request from another (#2052). The result's
        stdout is the body."""
        gh, api, flag, method, path, *rest = command
        if method in READS:
            return self.runner(command, input=stdin)
        result = self.runner([gh, api, flag, method, path, "-i", *rest], input=stdin)
        head, blank, body = (result.stdout or "").replace("\r\n", "\n").partition("\n\n")
        parts = head.split()
        status = parts[1] if head.startswith("HTTP/") and len(parts) > 1 else ""
        stderr = result.stderr or ""
        if status and result.returncode != 0 and EMPTY_REPLY.search(stderr):
            stderr = f"gh: HTTP {status} with an empty body ({method} {path})"
        request = REQUEST_ID.search(head)
        if result.returncode != 0 and request and stderr.strip():
            stderr = f"{stderr.rstrip()} (request {request.group(1)})"
        if result.returncode != 0:
            stderr = lane_refused(stderr, command, stdin, self.runner, head)
        return subprocess.CompletedProcess(command, result.returncode, body if status else result.stdout, stderr)

    def call(self, method: str, path: str, payload: dict | None = None, *, missing_ok: bool = False,
             queue: bool = True):
        path = current_path(path)
        if method == "GET" and payload is None and self.cache is not None:
            return self.cached_get(path, missing_ok)
        if self.cache is not None and method != "GET":
            self.forget(path)
        command = ["gh", "api", "--method", method, path]
        stdin = None
        body = payload.get("body") if isinstance(payload, dict) else None
        rewritten = readback.proxy_rewrites(body) if method in ("POST", "PATCH") and session_env.is_cloud() else []
        if rewritten:  # the proxy would store another text than the one sent: refuse before writing (#2433)
            raise Failed(f"the cloud proxy rewrites an angle-bracketed link address holding a space ({'; '.join(rewritten)}): "
                         "write the placeholder without the angle brackets or the space, as COMMENT_URL; nothing was written")
        if payload is not None:
            command += ["--input", "-"]
            stdin = json.dumps(payload)
        result = self.send(command, stdin)
        if result.returncode != 0 and UNAUTHORIZED.search(output_of(result)) and holds_app():
            _app_token.clear()  # the App's token went stale: one try with a fresh one, never more (#2054)
            result = self.send(command, stdin)
        if result.returncode != 0 and MOVED.search(f"{result.stderr or ''}{result.stdout or ''}"):
            moved = resolve_moved(path, self.runner)  # a rename the map lacks (#1582)
            if moved:
                command = [moved if part == path else part for part in command]
                path = moved
                if self.cache is not None:
                    self.forget(path)
                result = self.send(command, stdin)
        if result.returncode != 0 and "HTTP 404" in output_of(result):
            moved = resolve_moved_issue(path, self.runner)  # an issue moved to another repository (#2535)
            if moved:
                command = [moved if part == path else part for part in command]
                path = moved
                if self.cache is not None:
                    self.forget(path)
                result = self.send(command, stdin)
        if result.returncode != 0 and method not in READS and transient(output_of(result)):
            result = self.retried(method, path, payload, command, stdin, result, queue)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            if missing_ok and "HTTP 404" in detail:
                return None
            if method in READS:  # a write's refusal named the lane's scope in send
                detail = lane_refused(detail, command, stdin, self.runner)
            raise failure(detail, path)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def retried(self, method: str, path: str, payload: dict | None, command: list[str], stdin: str | None,
                result: subprocess.CompletedProcess, queue: bool) -> subprocess.CompletedProcess:
        """A write that met a 5xx, a timeout or an empty reply, tried again after growing, jittered waits.
        Before each try GitHub is asked whether the last one landed after all, so a write behind a 502 is
        never sent twice; one it cannot ask about, or that fails every try, goes to the outbox (#2054)."""
        for wait in RETRY_WAITS:
            pause(wait)
            if holds_app():
                _app_token.clear()
            state, found = self.landed(method, path, payload)
            if state:
                return subprocess.CompletedProcess(command, 0, json.dumps(found) if found is not None else "", "")
            if state is None:
                break
            result = self.send(command, stdin)
            if result.returncode == 0 or not transient(output_of(result)):
                return result
        where = self.outbox_dir if isinstance(self.outbox_dir, Path) else (
            None if self.outbox_dir is False else outbox.folder())
        if queue and where is not None:
            detail = (output_of(result).strip().splitlines() or [f"gh api {path} failed"])[-1]
            op = outbox.queue(where, method, path, payload, detail)
            raise Queued(f"{detail}; queued as {op} in {where}: `outbox.py replay` sends it once GitHub "
                         "is back; never send it again by hand")
        return result

    def landed(self, method: str, path: str, payload: dict | None) -> tuple[bool | None, object]:
        """(True, the item) when a write with a body is already on GitHub, by its marker or the same body;
        (False, None) when it is not, or carries no body, so sending it again changes nothing twice;
        (None, None) when GitHub cannot be read (#2054)."""
        body = payload.get("body") if isinstance(payload, dict) else None
        if not isinstance(body, str) or method not in ("POST", "PATCH"):
            return False, None
        found = outbox.marker().search(body)
        marker = found.group(0).strip() if found else None
        sent = outbox.unmarked(body)
        bare = path.split("?", 1)[0]
        try:
            if method == "PATCH":
                items = [self.call("GET", bare, queue=False)]
            elif bare.endswith("/issues"):
                items = self.call("GET", f"{bare}?state=all&sort=created&direction=desc&per_page=30", queue=False)
            else:
                items = self.pages(bare)
        except (Failed, ValueError):
            return None, None
        for item in items if isinstance(items, list) else []:
            text = item.get("body") if isinstance(item, dict) else None
            if text and ((marker and marker in text) or readback.matches(outbox.unmarked(text), sent)[0]):
                if any(key in item and item[key] != value for key, value in payload.items()
                       if key != "body" and isinstance(value, str)):
                    continue  # the same body, but a title or state this write sets is not there yet
                return True, item
        return False, None

    def pages(self, path: str, limit: int | None = None, key: str | None = None) -> list:
        """Every item of a list endpoint, page by page; never follows the `Link` header. `key` names
        the list inside an object answer, as `actions/runs` answers `{"workflow_runs": [...]}`."""
        joiner = "&" if "?" in path else "?"
        items: list = []
        page = 1
        while True:
            answer = self.call("GET", f"{path}{joiner}per_page={PER_PAGE}&page={page}") or ({} if key else [])
            chunk = (answer.get(key) or []) if key else answer
            items.extend(chunk)
            if len(chunk) < PER_PAGE or (limit is not None and len(items) >= limit):
                return items
            page += 1

    # --- the gh JSON shape -------------------------------------------------------------------

    @staticmethod
    def upper(value) -> str:
        return str(value or "").upper()

    def comments(self, repo: str, number: int, count=None) -> list[dict]:
        if count == 0:  # the list payload's own count: no call for an issue without comments (#1006)
            return []
        return [{
            "id": item.get("node_id"),
            "author": {"login": (item.get("user") or {}).get("login", "")},
            "authorAssociation": item.get("author_association"),
            "body": item.get("body") or "",
            "createdAt": item.get("created_at"),
            "includesCreatedEdit": item.get("updated_at") != item.get("created_at"),  # `by_time` reads it (#3581)
            "url": item.get("html_url"),
        } for item in self.pages(f"repos/{repo}/issues/{number}/comments")]

    def dependencies(self, repo: str, number: int, kind: str, count: int) -> dict:
        nodes = []
        if count:
            nodes = [{"number": item["number"], "state": self.upper(item.get("state")), "title": item.get("title"),
                      "url": item.get("html_url")}
                     for item in self.pages(f"repos/{repo}/issues/{number}/dependencies/{kind}")]
        return {"nodes": nodes, "totalCount": max(count, len(nodes))}

    def sub_issues(self, repo: str, number: int, count: int) -> dict:
        nodes = [self.reference(item) for item in self.pages(f"repos/{repo}/issues/{number}/sub_issues")] if count else []
        return {"nodes": nodes, "totalCount": max(count, len(nodes))}

    def parent(self, repo: str, item: dict, parents: dict | None = None, known: dict | None = None):
        """The issue's parent, from the payload's `parent_issue_url`: GitHub leaves the key out (or
        sends `null`) when there is none, so that costs no call, and a parent in `known` (issues by
        API path) none either (#1649)."""
        if parents is not None:
            return parents.get(item["number"])
        url = item.get("parent_issue_url")
        if not url:
            return None
        found = (known or {}).get(self.api_path(url))
        if found is None:
            found = self.call("GET", f"repos/{self.api_path(url)}", missing_ok=True)
        return self.reference(found) if found else None

    @staticmethod
    def api_path(url: str) -> str:
        """`owner/name/issues/N` of an API issue URL, lower case, the key of a `known` map (#1649)."""
        return url.split("/repos/", 1)[-1].lower()

    def known_parents(self, repo: str, found: list[dict]) -> dict:
        """The listed issues by API path, plus each parent outside them, fetched once (#1649)."""
        known = {f"{repo}/issues/{item['number']}".lower(): item for item in found}
        for item in found:
            url = item.get("parent_issue_url")
            if url and self.api_path(url) not in known:
                known[self.api_path(url)] = self.call("GET", f"repos/{self.api_path(url)}", missing_ok=True)
        return known

    @staticmethod
    def closing_numbers(repo: str, body: str) -> list[tuple[str, int]]:
        """The issues a pull request body closes, as (repository, number), in order, once each.
        shortcut: body keywords only; an issue linked in the sidebar is not seen, upgrade if one is needed."""
        found: list[tuple[str, int]] = []
        for match in CLOSING.finditer(body or ""):
            pair = ((match.group(1) or repo).lower(), int(match.group(2)))
            if pair not in found:
                found.append(pair)
        return found

    def closing_references(self, repo: str, item: dict) -> list[dict]:
        base = item.get("base") or {}
        default = (base.get("repo") or {}).get("default_branch")
        if default is not None and base.get("ref") != default:  # GitHub links keywords only into the default branch
            return []
        site = re.sub(r"/[^/]+/[^/]+/pull/\d+$", "", item.get("html_url") or "")  # the host the pull request is on
        return [{"number": number, "url": f"{site}/{owner_repo}/issues/{number}",
                 "repository": {"name": owner_repo.split("/")[1], "owner": {"login": owner_repo.split("/")[0]}}}
                for owner_repo, number in self.closing_numbers(repo.lower(), item.get("body") or "")]

    def closed_by(self, repo: str, number: int) -> list[dict]:
        """Open pull requests whose body closes this issue, from the issue's cross-references (#1511).
        shortcut: the timeline's source has no base branch, so a pull request into another branch counts."""
        found = []
        for event in self.pages(f"repos/{repo}/issues/{number}/timeline"):
            source = (event.get("source") or {}).get("issue") or {}
            if event.get("event") != "cross-referenced" or not source.get("pull_request") or source.get("state") != "open":
                continue
            owner_repo = ((source.get("repository") or {}).get("full_name") or repo).lower()
            if (repo.lower(), number) in self.closing_numbers(owner_repo, source.get("body") or "") and \
                    source["number"] not in [pull["number"] for pull in found]:
                found.append({"number": source["number"], "url": source.get("html_url"),
                              "repository": {"name": owner_repo.split("/")[1], "owner": {"login": owner_repo.split("/")[0]}}})
        return found

    def latest_reviews(self, repo: str, number: int) -> list[dict]:
        """Each reviewer's last review, as gh's latestReviews (#1511)."""
        latest: dict[str, dict] = {}
        for review in self.pages(f"repos/{repo}/pulls/{number}/reviews"):
            if review.get("state") == "PENDING":
                continue
            login = (review.get("user") or {}).get("login", "")
            latest.pop(login, None)
            latest[login] = {"author": {"login": login}, "authorAssociation": review.get("author_association"),
                             "body": review.get("body") or "", "submittedAt": review.get("submitted_at"),
                             "state": review.get("state") or "", "commit": {"oid": review.get("commit_id")}}
        return list(latest.values())

    @staticmethod
    def review_decision(reviews: list[dict]) -> str:
        """shortcut: never REVIEW_REQUIRED, since branch protection is admin-only in REST; the BLOCKED
        mergeStateStatus still holds such a pull request. Upgrade if a reader needs it (#1511)."""
        states = {review["state"] for review in reviews}
        return next((state for state in ("CHANGES_REQUESTED", "APPROVED") if state in states), "")

    def reference(self, item: dict) -> dict:
        return {"number": item["number"], "state": self.upper(item.get("state")), "title": item.get("title"),
                "url": item.get("html_url")}

    def parents(self, repo: str) -> dict:
        """Each sub-issue's parent, by number: every issue once, then `sub_issues` of each issue that
        has any, not one `parent` call per issue (#1006). Closed parents stay, for #667."""
        found = {}
        for item in self.pages(f"repos/{repo}/issues?state=all"):
            if int((item.get("sub_issues_summary") or {}).get("total") or 0):
                for child in self.pages(f"repos/{repo}/issues/{item['number']}/sub_issues"):
                    found[child["number"]] = self.reference(item)
        return found

    def shape(self, repo: str, item: dict, fields: list[str], parents: dict | None = None,
              known: dict | None = None) -> dict:
        summary = item.get("issue_dependencies_summary") or {}
        children = item.get("sub_issues_summary") or {}
        simple = {
            "number": lambda: item["number"],
            "id": lambda: item.get("node_id"),
            "title": lambda: item.get("title") or "",
            "body": lambda: item.get("body") or "",
            "url": lambda: item.get("html_url"),
            "state": lambda: self.upper(item.get("state")),
            "stateReason": lambda: self.upper(item.get("state_reason")),
            "createdAt": lambda: item.get("created_at"),
            "updatedAt": lambda: item.get("updated_at"),
            "closedAt": lambda: item.get("closed_at"),
            "labels": lambda: [{"id": label.get("node_id"), "name": label.get("name"),
                                "description": label.get("description") or "", "color": label.get("color")}
                               for label in item.get("labels") or []],
            "author": lambda: {"login": (item.get("user") or {}).get("login", "")},
            "assignees": lambda: [{"login": person.get("login")} for person in item.get("assignees") or []],
            "milestone": lambda: ({"title": item["milestone"].get("title"), "number": item["milestone"].get("number")}
                                  if item.get("milestone") else None),
            "comments": lambda: self.comments(repo, item["number"], item.get("comments")),
            "blockedBy": lambda: self.dependencies(repo, item["number"], "blocked_by",
                                                   int(summary.get("total_blocked_by") or 0)),
            "blocking": lambda: self.dependencies(repo, item["number"], "blocking", int(summary.get("total_blocking") or 0)),
            "parent": lambda: self.parent(repo, item, parents, known),
            # The list and view payloads count the sub-issues, so an issue without any costs no call (#1510).
            "subIssues": lambda: self.sub_issues(repo, item["number"], int(children.get("total") or 0)),
            "subIssuesSummary": lambda: {"completed": int(children.get("completed") or 0),
                                         "percentCompleted": int(children.get("percent_completed") or 0),
                                         "total": int(children.get("total") or 0)},
            "closedByPullRequestsReferences": lambda: self.closed_by(repo, item["number"]),
            # REST's `type` object, or null for an issue with no type (#3255).
            "issueType": lambda: ({"id": item["type"].get("node_id"), "name": item["type"].get("name"),
                                   "description": item["type"].get("description") or ""} if item.get("type") else None),
        }
        return {field: simple[field]() for field in fields}

    def pull(self, repo: str, item: dict, fields: list[str]) -> dict:
        if FULL_PULL_FIELDS & set(fields) and "mergeable" not in item:  # a list item (#1511)
            item = self.call("GET", f"repos/{repo}/pulls/{item['number']}")
        head_repo = ((item.get("head") or {}).get("repo") or {}).get("full_name")
        base_repo = ((item.get("base") or {}).get("repo") or {}).get("full_name")
        read: list = []

        def reviews() -> list[dict]:  # latestReviews and reviewDecision share one read
            if not read:
                read.append(self.latest_reviews(repo, item["number"]))
            return read[0]

        simple = {
            "number": lambda: item["number"],
            "title": lambda: item.get("title") or "",
            "body": lambda: item.get("body") or "",
            "url": lambda: item.get("html_url"),
            "state": lambda: "MERGED" if item.get("merged_at") else self.upper(item.get("state")),
            "headRefName": lambda: (item.get("head") or {}).get("ref") or "",
            "headRefOid": lambda: (item.get("head") or {}).get("sha") or "",
            "baseRefName": lambda: (item.get("base") or {}).get("ref") or "",
            "createdAt": lambda: item.get("created_at"),
            "updatedAt": lambda: item.get("updated_at"),
            "author": lambda: {"login": (item.get("user") or {}).get("login", "")},
            "comments": lambda: self.comments(repo, item["number"]),
            "isDraft": lambda: bool(item.get("draft")),
            "mergeable": lambda: MERGEABLE.get(item.get("mergeable"), "UNKNOWN"),
            "mergeStateStatus": lambda: self.upper(item.get("mergeable_state") or "unknown"),
            "mergedAt": lambda: item.get("merged_at"),
            "mergeCommit": lambda: {"oid": item["merge_commit_sha"]} if item.get("merged_at") else None,
            "baseRefOid": lambda: (item.get("base") or {}).get("sha") or "",
            # A fork deleted after its pull request leaves head.repo null: still another repository.
            "isCrossRepository": lambda: head_repo is None or head_repo != base_repo,
            "labels": lambda: [{"id": label.get("node_id"), "name": label.get("name"),
                                "description": label.get("description") or "", "color": label.get("color")}
                               for label in item.get("labels") or []],
            "files": lambda: [{"path": change.get("filename"), "additions": change.get("additions", 0),
                               "deletions": change.get("deletions", 0)}
                              for change in self.pages(f"repos/{repo}/pulls/{item['number']}/files")],
            "commits": lambda: [{"oid": commit.get("sha"),
                                 "messageHeadline": ((commit.get("commit") or {}).get("message") or "").split("\n", 1)[0],
                                 "messageBody": ((commit.get("commit") or {}).get("message") or "").partition("\n")[2].strip(),
                                 "authors": [{"login": (commit.get("author") or {}).get("login", ""),
                                              "name": ((commit.get("commit") or {}).get("author") or {}).get("name", ""),
                                              "email": ((commit.get("commit") or {}).get("author") or {}).get("email", "")}]}
                                for commit in self.pages(f"repos/{repo}/pulls/{item['number']}/commits")],
            "latestReviews": reviews,
            "reviewDecision": lambda: self.review_decision(reviews()),
            "closingIssuesReferences": lambda: self.closing_references(repo, item),
        }
        return {field: simple[field]() for field in fields}

    def workflow_names(self, repo: str) -> dict:
        return {item.get("id"): item.get("name") or "" for item in self.pages(f"repos/{repo}/actions/workflows",
                                                                             key="workflows")}

    def run_shape(self, repo: str, item: dict, fields: list[str], names: dict) -> dict:
        simple = {
            "databaseId": lambda: item["id"],
            # gh names a run by its workflow; REST's run `name` is the workflow's unless `run-name` is set.
            "workflowName": lambda: names.get(item.get("workflow_id")) or item.get("name") or "",
            "status": lambda: item.get("status") or "",
            "conclusion": lambda: item.get("conclusion") or "",
            "url": lambda: item.get("html_url"),
            "headSha": lambda: item.get("head_sha") or "",
            "event": lambda: item.get("event") or "",
            "displayTitle": lambda: item.get("display_title") or "",
            "createdAt": lambda: item.get("created_at"),
            "updatedAt": lambda: item.get("updated_at"),  # a Deploy's completion time (#2242)
            "jobs": lambda: [{"databaseId": job["id"], "name": job.get("name") or "", "status": job.get("status") or "",
                              "conclusion": job.get("conclusion") or "", "url": job.get("html_url"),
                              "startedAt": job.get("started_at"), "completedAt": job.get("completed_at")}
                             for job in self.pages(f"repos/{repo}/actions/runs/{item['id']}/jobs", key="jobs")],
        }
        return {field: simple[field]() for field in fields}

    # --- the subcommands ---------------------------------------------------------------------

    def answer(self, args: list[str], stdin: str | None) -> str:
        if len(args) < 2 or args[0] not in ("issue", "pr", "run"):
            raise Unsupported()
        group, verb, rest = args[0], args[1], args[2:]
        options, positional = parse(rest)
        repo = options.pop("repo", [None])[-1] or self.repository()
        jq = options.pop("jq", [None])[-1]
        output = self.dispatch(group, verb, repo, options, positional, stdin)
        return apply_jq(output, jq) if jq else output

    def dispatch(self, group: str, verb: str, repo: str, options: dict, positional: list[str], stdin: str | None) -> str:
        if group == "pr":
            return self.pulls(repo, verb, options, positional)
        if group == "run":
            return self.runs(repo, verb, options, positional)
        if verb == "view" and len(positional) == 1:
            fields = self.fields(options)
            item = self.call("GET", f"repos/{repo}/issues/{int(positional[0])}")
            home = note_home(repo, int(positional[0]), item)  # a moved issue: its comments and writes go there (#2571)
            return json.dumps(self.shape(home[0] if home else repo, item, fields)) + "\n"
        if verb == "list" and not positional:
            return self.listing(repo, options)
        if verb in ("edit", "comment", "close") and len(positional) == 1:
            number = int(positional[0])
            return getattr(self, verb)(repo, number, options, stdin)
        raise Unsupported()

    @staticmethod
    def fields(options: dict, supported: set[str] = SUPPORTED_FIELDS) -> list[str]:
        wanted = options.pop("json", [""])[-1]
        fields = [field for field in wanted.split(",") if field]
        if not fields or set(fields) - supported or options:
            raise Unsupported()
        return fields

    def pulls(self, repo: str, verb: str, options: dict, positional: list[str]) -> str:
        if verb == "view" and len(positional) == 1:
            fields = self.fields(options, PR_FIELDS)
            item = self.call("GET", f"repos/{repo}/pulls/{int(positional[0])}")
            return json.dumps(self.pull(repo, item, fields)) + "\n"
        if verb == "checks" and len(positional) == 1:
            fields = self.fields(options, CHECK_FIELDS)
            sha = self.call("GET", f"repos/{repo}/pulls/{int(positional[0])}")["head"]["sha"]
            found = self.pages(f"repos/{repo}/commits/{sha}/check-runs", key="check_runs")
            return json.dumps([self.check_shape(item, fields) for item in found]) + "\n"
        if verb == "list" and not positional:
            state = options.pop("state", ["open"])[-1]
            limit = int(options.pop("limit", ["30"])[-1])
            head = options.pop("head", [""])[-1]
            fields = self.fields(options, PR_FIELDS)
            if state not in ("open", "closed", "merged", "all") or (head and not re.fullmatch(r"[\w./-]+", head)):
                raise Unsupported()
            query = f"repos/{repo}/pulls?state={'closed' if state == 'merged' else state}"
            if head:  # gh's --head is a branch name; REST wants owner:branch
                query += f"&head={quote(repo.split('/')[0] + ':' + head)}"
            found = [item for item in self.pages(query, None if state == "merged" else limit)
                     if state != "merged" or item.get("merged_at")][:limit]
            return json.dumps([self.pull(repo, item, fields) for item in found]) + "\n"
        raise Unsupported()

    @staticmethod
    def check_shape(item: dict, fields: list[str]) -> dict:
        conclusion = item.get("conclusion")
        simple = {
            "name": lambda: item.get("name") or "",
            "state": lambda: str(conclusion or item.get("status") or "").upper(),
            "bucket": lambda: BUCKETS.get(conclusion, "fail") if conclusion else "pending",
            "link": lambda: item.get("html_url") or "",
            "startedAt": lambda: item.get("started_at"),
            "completedAt": lambda: item.get("completed_at"),
            "description": lambda: (item.get("output") or {}).get("title") or "",
        }
        return {field: simple[field]() for field in fields}

    def runs(self, repo: str, verb: str, options: dict, positional: list[str]) -> str:
        if verb == "view" and len(positional) == 1:
            fields = self.fields(options, RUN_FIELDS)
            item = self.call("GET", f"repos/{repo}/actions/runs/{int(positional[0])}")
            names = self.workflow_names(repo) if "workflowName" in fields else {}
            return json.dumps(self.run_shape(repo, item, fields, names)) + "\n"
        if verb == "list" and not positional and "commit" in options:
            sha = options.pop("commit")[-1]
            limit = int(options.pop("limit", ["20"])[-1])
            fields = self.fields(options, RUN_FIELDS - {"jobs"})
            if not re.fullmatch(r"[0-9a-fA-F]{4,40}", sha):
                raise Unsupported()
            found = self.pages(f"repos/{repo}/actions/runs?head_sha={sha}", limit, key="workflow_runs")[:limit]
            names = self.workflow_names(repo) if found and "workflowName" in fields else {}
            return json.dumps([self.run_shape(repo, item, fields, names) for item in found]) + "\n"
        if verb == "list" and not positional and "branch" in options:
            branch = options.pop("branch")[-1]
            workflow = options.pop("workflow", [""])[-1]
            limit = int(options.pop("limit", ["20"])[-1])
            fields = self.fields(options, RUN_FIELDS - {"jobs"})
            if not re.fullmatch(r"[\w./-]+", branch) or (workflow and not re.fullmatch(r"[\w.-]+", workflow)):
                raise Unsupported()
            base = f"repos/{repo}/actions/workflows/{workflow}/runs" if workflow else f"repos/{repo}/actions/runs"
            found = self.pages(f"{base}?branch={branch}", limit, key="workflow_runs")[:limit]
            names = self.workflow_names(repo) if found and "workflowName" in fields else {}
            return json.dumps([self.run_shape(repo, item, fields, names) for item in found]) + "\n"
        raise Unsupported()

    def listing(self, repo: str, options: dict) -> str:
        state = options.pop("state", ["open"])[-1]
        limit = int(options.pop("limit", ["30"])[-1])
        labels = options.pop("label", [])
        search = options.pop("search", [""])[-1]
        either = self.either(search) if " OR " in search and not labels else None
        terms = [] if either else search.split()
        title_only = "in:title" in terms  # the one search qualifier answered here (#3320)
        if title_only:
            terms = [term.strip('"') for term in terms if term != "in:title"]
        if state not in ("open", "closed", "all") or any(":" in term for term in terms):
            raise Unsupported()
        fields = self.fields(options)
        query = f"repos/{repo}/issues?state={state}"
        if labels:
            query += "&labels=" + ",".join(quote(label) for label in labels)
        found = []
        # With a search, every issue is read and filtered here, because search/issues is refused.
        for item in self.pages(query, None if terms or either else limit):
            if "pull_request" in item:
                continue
            text = f"{item.get('title') or ''}\n{'' if title_only else item.get('body') or ''}".lower()
            if self.any_of(either, item) if either else all(term.lower() in text for term in terms):
                found.append(item)
            if len(found) >= limit:
                break
        # Past one page, one map is fewer calls; below it, `parent_issue_url` needs a call only for a
        # parent outside the list (#1006, #1649).
        parents = self.parents(repo) if "parent" in fields and len(found) > PER_PAGE else None
        known = self.known_parents(repo, found) if "parent" in fields and parents is None else None
        # Each issue's own calls (comments, blockers) run a few at a time: one by one, about 300 calls
        # took about three minutes on 456 issues (#1006).
        with ThreadPoolExecutor(max_workers=READERS) as pool:
            shaped = list(pool.map(lambda item: self.shape(repo, item, fields, parents, known), found))
        return json.dumps(shaped) + "\n"

    @staticmethod
    def either(search: str) -> tuple[list[str], list[str]]:
        """The title words and label names of a search of `in:title WORD` and `label:"NAME"` clauses joined by ` OR `,
        which GitHub's search answers in one call (#3505); any other clause keeps the refusal."""
        words, labels = [], []
        for clause in search.split(" OR "):
            match = EITHER.fullmatch(clause.strip())
            if match is None:
                raise Unsupported()
            if match["word"]:
                words.append(match["word"].lower())
            else:
                labels.append((match["quoted"] or match["label"]).lower())
        return words, labels

    @staticmethod
    def any_of(either: tuple[list[str], list[str]], item: dict) -> bool:
        """Whether ITEM's title holds one of the words or ITEM carries one of the labels; a word inside a longer one
        matches too, a superset of GitHub's word search."""
        words, labels = either
        title = (item.get("title") or "").lower()
        return any(word in title for word in words) or any((label.get("name") or "").lower() in labels
                                                            for label in item.get("labels") or [])

    @staticmethod
    def text(options: dict, stdin: str | None, name: str = "body") -> str | None:
        if f"{name}-file" in options:
            source = options.pop(f"{name}-file")[-1]
            if source != "-":
                with open(source, encoding="utf-8") as stream:
                    return stream.read()
            return stdin or ""
        if name in options:
            return options.pop(name)[-1]
        return None

    def edit(self, repo: str, number: int, options: dict, stdin: str | None) -> str:
        payload = {}
        body = self.text(options, stdin)
        if body is not None:
            payload["body"] = body
        if "title" in options:
            payload["title"] = options.pop("title")[-1]
        add = [name for value in options.pop("add-label", []) for name in value.split(",") if name]
        remove = [name for value in options.pop("remove-label", []) for name in value.split(",") if name]
        if options or not (payload or add or remove):
            raise Unsupported()
        if payload:
            url = self.call("PATCH", f"repos/{repo}/issues/{number}", payload).get("html_url")
        else:
            url = self.call("GET", f"repos/{repo}/issues/{number}").get("html_url")
        # A cloud session's label edits (#905): REST adds and removes labels one call each; removing
        # a label the issue lacks is no error, as for `gh issue edit --remove-label`.
        if add:
            self.call("POST", f"repos/{repo}/issues/{number}/labels", {"labels": add})
        for name in remove:
            self.call("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(name)}", missing_ok=True)
        return f"{url}\n"

    def comment(self, repo: str, number: int, options: dict, stdin: str | None) -> str:
        body = self.text(options, stdin)
        if body is None or options:
            raise Unsupported()
        item = self.call("POST", f"repos/{repo}/issues/{number}/comments", {"body": body})
        return f"{item.get('html_url')}\n"

    def close(self, repo: str, number: int, options: dict, stdin: str | None) -> str:
        reason = options.pop("reason", ["completed"])[-1]
        options.pop("duplicate-of", None)  # the "Duplicate of #N" comment carries it; REST has no field
        if reason not in STATE_REASONS or options:
            raise Unsupported()
        self.call("PATCH", f"repos/{repo}/issues/{number}", {"state": "closed", "state_reason": STATE_REASONS[reason]})
        return ""

    def repository(self) -> str:
        """OWNER/NAME of the checkout's origin; `gh repo view` itself needs GraphQL."""
        result = self.runner(["git", "remote", "get-url", "origin"])
        name = origin_name(result.stdout) if result.returncode == 0 else None
        if not name:
            raise Failed("no --repo and no GitHub origin remote to read it from")
        return name


VALUED = {"repo", "R", "json", "jq", "state", "s", "limit", "L", "label", "l", "search", "S", "body", "b",
          "body-file", "F", "title", "t", "reason", "r", "duplicate-of", "commit", "c", "add-label", "remove-label",
          "branch", "workflow", "head", "H"}
SHORT = {"R": "repo", "s": "state", "L": "limit", "l": "label", "S": "search", "b": "body", "F": "body-file",
         "t": "title", "r": "reason", "c": "commit", "H": "head"}


def parse(args: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """gh-style options as {name: [values]} and the positional arguments; an unknown flag is unsupported."""
    options: dict[str, list[str]] = {}
    positional: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg.startswith("-") and arg != "-":
            name, _, inline = arg.lstrip("-").partition("=")
            if name not in VALUED:
                raise Unsupported()
            if not inline:
                index += 1
                if index >= len(args):
                    raise Unsupported()
                inline = args[index]
            options.setdefault(SHORT.get(name, name), []).append(inline)
        else:
            positional.append(arg)
        index += 1
    return options, positional


def quote(text: str) -> str:
    return url_quote(text, safe="")


def apply_jq(output: str, expression: str) -> str:
    """`gh --jq`: the expression over the JSON answer, strings printed raw (#1221)."""
    result = subprocess.run(["jq", "-r", expression], input=output, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise Failed(f"jq: {(result.stderr or '').strip() or 'failed'}")
    return result.stdout


THREADS_QUERY = """query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $number) { reviewThreads(first: 100) { nodes { id isResolved isOutdated path line
  comments(first: 100) { nodes { databaseId } } } } } } }"""
RESOLVE_MUTATION = "mutation($id: ID!) { %s(input: {threadId: $id}) { thread { isResolved } } }"


def review_threads(args: list[str], runner: Runner | None = None) -> subprocess.CompletedProcess:
    """`review-threads <PR> [--repo R] [--resolve ID | --unresolve ID]`: GraphQL, else the CCR routes."""
    runner = runner or default_runner
    prog = ["gh_rest.py", "review-threads", *args]
    number, repo, action, comment = None, None, None, None
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("--repo", "-R", "--resolve", "--unresolve") and index + 1 < len(args):
            value = args[index + 1]
            if arg in ("--repo", "-R"):
                repo = value
            else:
                action, comment = arg[2:], value
            index += 2
        elif number is None and arg.isdigit():
            number, index = int(arg), index + 1
        else:
            return subprocess.CompletedProcess(prog, 2, "", f"review-threads: unexpected argument {arg!r}\n")
    if number is None or (comment is not None and not comment.isdigit()):
        return subprocess.CompletedProcess(prog, 2, "", "usage: gh_rest.py review-threads <PR> [--repo R] "
                                                       "[--resolve ID | --unresolve ID]\n")
    rest = Rest(runner, cache=False)
    try:
        repo = current_repo(repo or rest.repository())
        owner, name = repo.split("/")
        result = runner(["gh", "api", "graphql", "-f", f"query={THREADS_QUERY}", "-F", f"owner={owner}",
                         "-F", f"name={name}", "-F", f"number={number}"], input=None)
        if refused(result):
            base = f"repos/{repo}/pulls/{number}/ccr"
            answer = (rest.call("POST", f"{base}/comments/{comment}/{action}") if action
                      else rest.call("GET", f"{base}/review_threads"))
        elif result.returncode != 0:
            raise failure((result.stderr or result.stdout or "").strip(), "graphql")
        else:
            nodes = json.loads(result.stdout)["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
            threads = [{"resolved": node["isResolved"], "outdated": node["isOutdated"], "path": node["path"],
                        "line": node["line"], "comment_ids": [c["databaseId"] for c in node["comments"]["nodes"]],
                        "id": node["id"]} for node in nodes]
            if not action:
                answer = [{key: value for key, value in thread.items() if key != "id"} for thread in threads]
            else:
                thread = next((t for t in threads if int(comment) in t["comment_ids"]), None)
                if thread is None:
                    raise Failed(f"no review thread on pull request #{number} contains comment {comment}")
                mutation = "resolveReviewThread" if action == "resolve" else "unresolveReviewThread"
                done = runner(["gh", "api", "graphql", "-f", f"query={RESOLVE_MUTATION % mutation}",
                               "-F", f"id={thread['id']}"], input=None)
                if done.returncode != 0:
                    raise failure((done.stderr or done.stdout or "").strip(), "graphql")
                resolved = json.loads(done.stdout)["data"][mutation]["thread"]["isResolved"]
                answer = {"comment_ids": thread["comment_ids"], "resolved": resolved}
    except Failed as error:
        return subprocess.CompletedProcess(prog, 1, "", f"{error}\n")
    return subprocess.CompletedProcess(prog, 0, json.dumps(answer) + "\n", "")


def main(argv: list[str]) -> int:
    if not argv:
        sys.stderr.write("usage: gh_rest.py <gh arguments> (any gh command; issue, pr and run forms fall back to REST)\n"
                         "       gh_rest.py review-threads <PR> [--repo R] [--resolve ID | --unresolve ID]\n"
                         "       gh_rest.py current-repo OWNER/NAME\n")
        return 2
    if argv[0] == "current-repo":  # the shell's `current_repo`, for a name read from origin (#1391)
        if len(argv) != 2:
            sys.stderr.write("usage: gh_rest.py current-repo OWNER/NAME\n")
            return 2
        print(current_repo(argv[1]))
        return 0
    if argv[0] == "review-threads":
        result = review_threads(argv[1:])
        sys.stdout.write(result.stdout or "")
        sys.stderr.write(result.stderr or "")
        return result.returncode
    stdin = sys.stdin.read() if "-" in argv else None
    result = run(argv, stdin=stdin)
    sys.stdout.write(result.stdout or "")
    sys.stderr.write(result.stderr or "")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
