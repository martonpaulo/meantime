#!/usr/bin/env python3
"""GitHub's one port: domain operations that return plain data, over `gh_rest` as the only transport (#1220).

A caller asks for `issue`, `issues`, `comment`, `close`, `runs_for`, `file`, `origin_repo` or
`default_branch`, never for a `gh` argument list, so the next change in `gh` or the GitHub API is
fixed here. `validate_gh_env` in `tests/validate_repository.py` counts the raw `gh` argument lists
left outside this file and `gh_rest.py`, and that count only goes down.

A failed call raises `gh_rest.Failed`; nothing here returns a success-shaped default. Every
operation takes an optional `runner`, the seam a test fakes, as `gh_rest.Rest` does.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import gh_rest  # noqa: E402

Failed = gh_rest.Failed
ISSUE_PAGE = "https://github.com/%s/issues/%d"
CLONE_URL = "https://github.com/%s.git"
NAME = gh_rest.REPOSITORY_NAME


class OriginUnreadable(Exception):
    """The checkout's `origin` names no GitHub repository."""


def rest(runner=None) -> gh_rest.Rest:
    return gh_rest.Rest(runner or gh_rest.default_runner)


# --- the checkout ------------------------------------------------------------------------------

def git(checkout: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, check=False)


# The checkout reads a run repeats, kept while one is on (#2969): `land.py` turns it on for its run, where
# origin's URL and origin/HEAD never move, and read each a few times a landing; every other caller reads Git
# each time, as a long-lived watcher must.
READS: dict[tuple, subprocess.CompletedProcess] | None = None


def remembered(checkout: Path, *args: str) -> subprocess.CompletedProcess:
    """`git(checkout, *args)`, read once per checkout while `READS` is on."""
    if READS is None:
        return git(checkout, *args)
    key = (str(Path(checkout).resolve()), *args)
    if key not in READS:
        READS[key] = git(checkout, *args)
    return READS[key]


GIT_DIRS = ("rev-parse", "--absolute-git-dir", "--path-format=absolute", "--git-common-dir")


def git_dirs(checkout: Path | str) -> tuple[Path, Path] | None:
    """(the checkout's Git folder, the one its worktrees share), read once per checkout while `READS` is on, so
    claims, render_evidence, landing_rate, local_pass, run_state and cloud_gate share one `git` start a land.py
    run (#2969). None while `READS` is off or Git cannot read them: the caller then reads Git its own way, as
    before. A failed read is not kept, so a checkout the run makes later is read again."""
    if READS is None:
        return None
    key = (str(Path(checkout).resolve()), *GIT_DIRS)
    if key not in READS:
        READS[key] = git(Path(checkout), *GIT_DIRS)
    lines = READS[key].stdout.splitlines() if READS[key].returncode == 0 else []
    if len(lines) != 2 or not all(line.strip() for line in lines):
        del READS[key]
        return None
    return Path(lines[0].strip()), Path(lines[1].strip())


def origin_repo(checkout: Path | str = ".") -> str:
    """OWNER/NAME of the checkout's `origin`, under its name today (`gh_rest.current_repo`)."""
    result = remembered(Path(checkout), "remote", "get-url", "origin")
    name = gh_rest.origin_name(result.stdout) if result.returncode == 0 else None
    if not name:
        raise OriginUnreadable(f"{checkout}: origin names no GitHub repository")
    return name


def issue_page(repository: str, number: int) -> str:
    """The page of an issue, for a person to open."""
    return ISSUE_PAGE % (repository, number)


def default_branch(checkout: Path | str) -> str:
    """origin/HEAD's branch; else `main` or `master` when origin has it, since a cloud clone has no
    origin/HEAD (#1000, #1220); else `main`. bench-checkpoint's `checkpoint_records.default_branch`
    reads the same way, with no import from another skill (#1235)."""
    checkout = Path(checkout)
    name = remembered(checkout, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    if "/" in name:
        return name.split("/", 1)[1]
    for branch in ("main", "master"):
        if remembered(checkout, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}").returncode == 0:
            return branch
    return "main"


def landing_branch(checkout: Path | str) -> str:
    """The branch a landing rebases onto and pushes to (#1786): the checkout's `- Landing branch:`
    policy line, else `default_branch`, so a repository without the line lands as before."""
    import policy_text  # a leaf beside this file, read only here
    return policy_text.landing_branch(policy_text.text(checkout)) or default_branch(checkout)


def repo_arg(parser: argparse.ArgumentParser, value: str | None, checkout: Path | str = ".") -> str:
    """A script's `--repo`: OWNER/NAME as given, else the checkout's origin; a usage error (exit 2)
    when it is malformed or there is no origin to read (#1220)."""
    if value is None:
        try:
            return origin_repo(checkout)
        except OriginUnreadable:
            parser.error("no --repo, and origin names no GitHub repository; pass --repo OWNER/NAME")
    if not NAME.fullmatch(value):
        parser.error(f"--repo must be OWNER/NAME, got {value!r}")
    return gh_rest.current_repo(value)


REPO_HELP = "OWNER/NAME (default: origin's repository)"
ORIGIN = "<origin>"  # a `--repo` default: the checkout's origin, read after parsing (#1220)


def origin_default(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Replace a `--repo` left at ORIGIN with the origin of `--checkout` (else the current folder), or
    exit 2 when there is none; an optional `--repo` that defaults to None keeps its own meaning. A
    `--repo` given beside a `--checkout` must be that checkout's repository (`same_checkout`)."""
    if getattr(args, "repo", None) == ORIGIN:
        args.repo = repo_arg(parser, None, getattr(args, "checkout", None) or ".")
    elif getattr(args, "repo", None) and getattr(args, "checkout", None):
        same_checkout(parser, args.repo, args.checkout)


def same_checkout(parser: argparse.ArgumentParser, repo: str, checkout: Path | str) -> None:
    """Exit 2 when `checkout`'s origin is another GitHub repository than `repo` (#1948): run from one
    project's folder, `handoff_list.py --repo <another>` listed the folder's branches as the other's.
    An origin that names no GitHub repository (a test's bare repository) is not refused."""
    try:
        found = origin_repo(checkout)
    except OriginUnreadable:
        return
    if found.lower() != gh_rest.current_repo(repo).lower():
        parser.error(f"--checkout {checkout} is a checkout of {found}, not of --repo {repo}; "
                     f"pass --checkout <a checkout of {repo}>")


# --- issues ------------------------------------------------------------------------------------

def issue(repo: str, number: int, runner=None) -> dict:
    return rest(runner).call("GET", f"repos/{repo}/issues/{number}")


def issues(repo: str, state: str = "open", labels: tuple[str, ...] = (), limit: int | None = None,
           runner=None) -> list[dict]:
    """The repository's issues, pull requests left out (REST lists both)."""
    path = f"repos/{repo}/issues?state={state}"
    if labels:
        path += "&labels=" + quote(",".join(labels))
    found = [item for item in rest(runner).pages(path, limit) if "pull_request" not in item]
    return found[:limit] if limit is not None else found


def issue_list(repo: str, fields: str, *, state: str = "open", labels: tuple[str, ...] = (), search: str | None = None,
               limit: int, runner=None) -> list[dict]:
    """`gh issue list` in gh's JSON shape: GitHub's search where gh runs, its REST answer where GraphQL is
    refused (#903). The one place its argument list is written (#1591)."""
    args = ["issue", "list", "--repo", repo]
    for label in labels:
        args += ["--label", label]
    args += ["--state", state]
    if search is not None:
        args += ["--search", search]
    result = gh_rest.run([*args, "--limit", str(limit), "--json", fields], runner=runner)
    if result.returncode != 0:
        raise Failed(f"gh issue list failed: {(result.stderr or '').strip() or result.returncode}")
    try:
        found = json.loads(result.stdout or "null")
    except ValueError:
        found = None
    if not isinstance(found, list):
        raise Failed("gh issue list returned no list")
    return found


def pr_view(repo: str, pr: str, fields: str, runner=None) -> dict:
    """`gh pr view` in gh's JSON shape (#1591); `fromBody` is True when GraphQL was refused and the REST
    answer read the closing references from the body's keywords alone (#1511)."""
    result = gh_rest.run(["pr", "view", pr, "--repo", repo, "--json", fields], runner=runner)
    if result.returncode != 0:
        raise Failed(f"`gh pr view {pr}` failed: {(result.stderr or '').strip() or result.returncode}")
    try:
        return dict(json.loads(result.stdout), fromBody=getattr(result, "rest", False))
    except (TypeError, ValueError):
        raise Failed(f"`gh pr view {pr}` printed no JSON object") from None


def gh_out(args: list[str], *, stdin: str | None = None, runner=None) -> str:
    """The stdout of `gh <args>` through `gh_rest.run`, the REST answer where GraphQL is refused; raises
    Failed with gh's error text. Only the named operations below call it (#1591)."""
    result = gh_rest.run(args, stdin=stdin, runner=runner)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise Failed(f"`gh {' '.join(args[:2])}` failed: {detail or result.returncode}")
    return result.stdout or ""


def raising(error: type[Exception], operation, *args, **kwargs):
    """`operation(*args, **kwargs)`, its Failed raised as the caller's own `error` type with the same text,
    for a script whose checks stop on one exception (#1591)."""
    try:
        return operation(*args, **kwargs)
    except Failed as failure:
        raise error(str(failure)) from failure


def gh_json(args: list[str], runner=None):
    text = gh_out(args, runner=runner)
    try:
        return json.loads(text)
    except ValueError:
        raise Failed(f"`gh {' '.join(args[:2])}` returned malformed JSON") from None


def issue_view(repo: str | None, number: int | str, fields: str, runner=None) -> dict:
    """`gh issue view` in gh's JSON shape; without `repo`, gh reads the checkout's (#1591)."""
    return gh_json(["issue", "view", str(number), *(["--repo", repo] if repo else []), "--json", fields], runner)


def rest_write(operation, repo: str, number: int, options: dict, stdin: str | None) -> None:
    """One of `gh_rest.Rest`'s issue writes; a request REST cannot express is Failed, as gh's refusal was."""
    try:
        operation(repo, number, options, stdin)
    except gh_rest.Unsupported:
        raise Failed(f"{operation.__name__} #{number}: REST cannot express {sorted(options)}") from None


def issue_edit(repo: str, number: int, *, body: str | None = None, title: str | None = None,
               add: tuple[str, ...] | list[str] = (), remove: tuple[str, ...] | list[str] = (), runner=None) -> None:
    """The body and title in one REST PATCH and each label in one call, never `gh issue edit`'s GraphQL
    (#1591, #2053); removing a label the issue lacks is no error, as for `--remove-label`."""
    transport = rest(runner)
    fields = {key: value for key, value in (("body", body), ("title", title)) if value is not None}
    if fields:
        transport.call("PATCH", f"repos/{repo}/issues/{number}", fields)
    for name in add:  # POST labels creates an unknown label silently, so each must exist (#2053)
        if transport.call("GET", f"repos/{repo}/labels/{quote(name)}", missing_ok=True) is None:
            raise Failed(f"issue_edit #{number}: label {name!r} does not exist in {repo}")
    if add:
        transport.call("POST", f"repos/{repo}/issues/{number}/labels", {"labels": list(add)})
    for name in remove:
        transport.call("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(name)}", missing_ok=True)


def issue_comment(repo: str, number: int, body: str, runner=None) -> None:
    """One comment through REST, never `gh issue comment`'s GraphQL (#1591, #2053)."""
    comment(repo, number, body, runner)


def issue_close(repo: str, number: int, reason: str, runner=None) -> None:
    """Close with its reason through REST (`PATCH issues/N`), never `gh issue close`'s GraphQL, which a
    cloud session's proxy refuses (#1591, #2053). REST has no duplicate field: `close_issue.py`'s
    "Duplicate of #N" comment carries it."""
    rest_write(rest(runner).close, repo, number, {"reason": [reason]}, None)


def run_view(repo: str, run: int | str, fields: str, runner=None) -> dict:
    """`gh run view` in gh's JSON shape (#1591)."""
    return gh_json(["run", "view", str(run), "--repo", repo, "--json", fields], runner)


def api_text(path: str, *, method: str | None = None, jq: str | None = None, fields: tuple[str, ...] = (),
             runner=None) -> str:
    """`gh api [--method M] PATH [-F k=v ...] [--jq EXPR]`'s stdout, for a read or write with no domain name
    yet; `jq` keeps gh's filtering, so the answer is the value alone (#1591)."""
    args = ["api", *(["--method", method] if method else []), path]
    for field in fields:
        args += ["-F", field]
    if jq is not None:
        args += ["--jq", jq]
    return gh_out(args, runner=runner)


def api_json(path: str, *, method: str | None = None, runner=None):
    """`gh api [--method M] PATH`, parsed (#1591)."""
    return gh_json(["api", *(["--method", method] if method else []), path], runner)


def comment(repo: str, number: int, body: str, runner=None) -> dict:
    return rest(runner).call("POST", f"repos/{repo}/issues/{number}/comments", {"body": body})


def close(repo: str, number: int, reason: str = "completed", runner=None) -> dict:
    return rest(runner).call("PATCH", f"repos/{repo}/issues/{number}", {"state": "closed", "state_reason": reason})


# --- runs and files ----------------------------------------------------------------------------

RUN_FIELDS = "databaseId,workflowName,status,conclusion,url,event,displayTitle"


def gh_list_runs(args: list[str], repo: str | None, fields: str, limit: int, runner=None) -> list[dict]:
    """`gh run list` in gh's JSON shape, answered through REST when GraphQL is refused (#903)."""
    command = ["run", "list", *args, "--limit", str(limit), "--json", fields] + (["--repo", repo] if repo else [])
    result = gh_rest.run(command, runner=runner)
    if result.returncode != 0:
        raise Failed(f"`gh run list` failed: {(result.stderr or '').strip() or result.returncode}")
    try:
        return json.loads(result.stdout or "[]")
    except ValueError:
        raise Failed("`gh run list` printed no JSON") from None


def runs_for(repo: str | None, sha: str, fields: str = RUN_FIELDS, limit: int = 100, runner=None) -> list[dict]:
    """Every workflow run of one commit, newest first, in gh's `run list` shape."""
    return gh_list_runs(["--commit", sha], repo, fields, limit, runner)


def runs_on(repo: str | None, branch: str, workflow: str, fields: str = RUN_FIELDS, limit: int = 100,
            runner=None) -> list[dict]:
    """The newest runs of one workflow on a branch (every workflow when `workflow` is empty), newest
    first, in gh's `run list` shape."""
    return gh_list_runs(["--branch", branch] + (["--workflow", workflow] if workflow else []), repo, fields, limit, runner)


def dispatch(repo: str | None, workflow: str, ref: str, runner=None, inputs: dict[str, str] | None = None) -> None:
    """Start a workflow on `ref` with `inputs` through REST; without `repo`, gh resolves `{owner}/{repo}`."""
    path = f"repos/{repo or '{owner}/{repo}'}/actions/workflows/{workflow}/dispatches"
    given = [part for name, value in (inputs or {}).items() for part in ("-f", f"inputs[{name}]={value}")]
    result = (runner or gh_rest.default_runner)(["gh", "api", "-X", "POST", path, "-f", f"ref={ref}", *given], input=None)
    if result.returncode != 0:
        raise Failed(f"dispatching {workflow} on {ref} failed: {(result.stderr or '').strip() or result.returncode}")


def file(repo: str, path: str, ref: str | None = None, runner=None) -> str | None:
    """A file's text at `ref` (default branch when None), or None when GitHub has no such file. A file that is
    not text, or begins with git-crypt's header, raises Failed: a git-crypt repository holds it encrypted (#3288)."""
    query = f"?ref={quote(ref, safe='')}" if ref else ""
    answer = rest(runner).call("GET", f"repos/{repo}/contents/{quote(path)}{query}", missing_ok=True)
    if answer is None:
        return None
    if not isinstance(answer, dict) or answer.get("encoding") != "base64":
        raise Failed(f"repos/{repo}/contents/{path}: not a file")
    raw = base64.b64decode(answer["content"])
    if raw.startswith(b"\0GITCRYPT\0"):
        raise Failed(f"repos/{repo}/contents/{path}: not text (encrypted?); read its unlocked checkout")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Failed(f"repos/{repo}/contents/{path}: not text (encrypted?); read its unlocked checkout") from error


# --- the scanner's reads ------------------------------------------------------------------------
# The same `gh api` forms the scanner always sent, which the suites' `gh` fronts answer word for word,
# each bounded by `timeout` seconds: a commit hook never hangs on GitHub (#1220).

def job_log(repo: str, job: int, runner=None) -> str:
    """One Actions job's log, as text: the endpoint answers no JSON, and gh refuses a log holding escape
    sequences (a runner's colours) without --allow-escape-sequences (#1449, #1591)."""
    got = gh_rest.run(["api", "--allow-escape-sequences", f"repos/{repo}/actions/jobs/{job}/logs"], runner=runner)
    if got.returncode != 0:
        raise Failed((got.stderr or "").strip() or f"exit {got.returncode}")
    return got.stdout


def latest_release(repo: str, runner=None) -> str:
    """The tag name of the repository's latest release (#1591)."""
    return str(rest(runner).call("GET", f"repos/{repo}/releases/latest").get("tag_name") or "")


READ_SECONDS = 15  # a commit hook's bound on one read


def gh_read(args: list[str], timeout: int = READ_SECONDS) -> str:
    """The stdout of one read-only `gh api --method GET ...`; raises Failed on any failure, also when the
    answer is not UTF-8 text (a git-crypt file, #3155)."""
    try:
        result = subprocess.run(["gh", "api", "--method", "GET", *args], capture_output=True, text=True,
                                check=False, timeout=timeout, env=gh_rest.gh_env(args=["api", "--method", "GET", *args]))
    except UnicodeDecodeError as error:
        raise Failed(f"gh api {args[-1] if args else ''}: the answer is not text") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise Failed(f"gh api {args[-1] if args else ''}: {error}") from error
    if result.returncode != 0:
        raise gh_rest.failure((result.stderr or result.stdout or "").strip(), args[-1] if args else "")
    return result.stdout


def identity() -> tuple[str | None, str | None]:
    """The authenticated login and profile name."""
    text = gh_read(["user", "--jq", '.login + "\t" + (.name // "")'])
    if "\t" not in text:
        raise Failed("gh api user: no login in the answer")
    login, name = text.strip("\n").split("\t", 1)
    return (login.strip() or None), (name.strip() or None)


def is_private(repo: str) -> bool:
    value = gh_read([f"repos/{repo}", "--jq", ".private"]).strip()
    if value not in {"true", "false"}:
        raise Failed(f"repos/{repo}: no visibility in the answer")
    return value == "true"


def raw_file(repo: str, path: str) -> str:
    """A file's text on the default branch, read raw."""
    return gh_read(["-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/{path}"])


# --- the long tail -----------------------------------------------------------------------------

def gh_argv(args: list[str]) -> list[str]:
    """The argv of `gh <args>`, for a caller that runs it through its own bounded or faked runner; the
    `gh` word lives here, so the argv ratchet sees every form in one file."""
    return ["gh", *args]


def command(args: list[str], stdin: str | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    """`gh <args>` for a form with no REST operation here (`secret set`, which encrypts; `repo list`;
    `api graphql`; `label create|edit|delete`), under `gh_env()`; never raises for a gh failure."""
    return subprocess.run(gh_argv(args), input=stdin, capture_output=True, text=True, check=False,
                          timeout=timeout, env=gh_rest.gh_env(args=args))


def routed(args: list[str], stdin: str | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    """`gh <args>` through `gh_rest.run`, so a form the cloud's gh or proxy refuses gets its REST answer, with
    `timeout` seconds on each call it makes; the `command` a part's reader is handed (#3255)."""
    def runner(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
        return gh_rest.default_runner(argv, timeout=timeout, **kwargs)
    return gh_rest.run(args, stdin=stdin, runner=runner)


def rate_limit() -> dict:
    """The core REST quota (`remaining`, `limit`, `reset`); reading it costs none."""
    return api("GET", "rate_limit", cached=False)["resources"]["core"]


def api(method: str, path: str, payload: dict | None = None, *, missing_ok: bool = False, cached: bool = True,
        runner=None):
    """One REST call with no domain name yet; prefer a named operation above. `cached=False` skips the
    conditional-GET store, for a readback that must see the write it follows."""
    transport = gh_rest.Rest(runner or gh_rest.default_runner, cache=None if cached else False)
    return transport.call(method, path, payload, missing_ok=missing_ok)


def pages(path: str, limit: int | None = None, key: str | None = None, runner=None) -> list:
    return rest(runner).pages(path, limit, key)


def main(argv: list[str]) -> int:
    """`github_port.py origin [CHECKOUT]` prints the checkout's OWNER/NAME, or exits 2 (#1220)."""
    if len(argv) not in (1, 2) or argv[0] != "origin":
        sys.stderr.write("usage: github_port.py origin [CHECKOUT]\n")
        return 2
    try:
        print(origin_repo(argv[1] if len(argv) == 2 else "."))
    except OriginUnreadable as error:
        sys.stderr.write(f"{error}; pass --repo OWNER/NAME\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
