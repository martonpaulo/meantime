#!/usr/bin/env python3
"""Where a project keeps its notes, drafts and rebuildable files, and where a hook keeps Workbench's own state
(#704, #1214, #2999).

One rule names the place of every file a tool keeps outside a project's code: `topic` and `found`. The places are
the storage standard's (`where-files-go.md`): `notes`, `lan`, `cloud` and `.cache`. A project that has no such
place yet keeps the old `.scratch`, so both layouts work until every project has moved; `storage_places.py` makes
the places. No other script builds these paths.

`bench sync` runs the hooks from a read-only installed worktree, `<install>/<sha>`, that the next
sync removes. State written there would fail or be lost, so a hook resolves its checkout through
the worktree's `.git` file (`gitdir: <checkout>/.git/worktrees/<name>`) and writes under that
checkout. A script run from the checkout itself, or from a copy with no `.git` file, keeps its own
folder.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

NOTES, LAN, CLOUD, CACHE = "notes", "lan", "cloud", ".cache"
PLACES = (NOTES, LAN, CLOUD, CACHE)
OLD = ".scratch"  # the one folder before #2999, still read, and written where a project has no places yet
HANDOFF, HANDOFF_STATE, JOURNAL = "handoffs/handoff.md", "handoffs/state.md", "handoffs/journal.jsonl"
WORKTREES, TRAIN = "worktrees", "landing-train"
TRAIN_WORKTREE = TRAIN + "/worktree"  # land_train.py makes it, clean_builds.py leaves it alone (#2559)
WORKTREES_APP = "workbench"  # their folder under the per-user data has the new name since it was made (#3010)
# The place of each topic, the longest name first; any other topic is work in progress, so `lan`. The handoff's
# mechanical state and the run journal hold this machine's paths, so they never go to `notes`, which Git keeps.
TOPICS = {HANDOFF_STATE: LAN, JOURNAL: LAN, "handoffs": NOTES,
          "ci-gates.log": CACHE, "cloud-gate": CACHE, "memory-homes": CACHE, "owner-language": CACHE, "question-gate": CACHE,
          WORKTREES: OLD, TRAIN: OLD, "locks": OLD}  # made before #3010: a tool removes its own, `worktree` makes no more

# Each per-user root's app name, one place each (#1670). They differ today, and the folders stay where
# they are; the #705 and #1636 renames change these two constants and nothing else.
CACHE_APP = "skd"
CONFIG_APP = "skill-deck"
# The XDG Base Directory variables and their defaults under HOME.
XDG = {"cache": ("XDG_CACHE_HOME", ".cache"), "state": ("XDG_STATE_HOME", ".local/state"),
       "config": ("XDG_CONFIG_HOME", ".config"), "data": ("XDG_DATA_HOME", ".local/share")}


def checkout(root: Path) -> Path:
    """The development checkout that owns ROOT, or ROOT itself."""
    marker = root / ".git"
    try:
        text = marker.read_text(encoding="utf-8") if marker.is_file() else ""
    except OSError:
        return root
    if not text.startswith("gitdir:"):
        return root
    gitdir = Path(text.split(":", 1)[1].strip())
    if not gitdir.is_absolute():
        gitdir = (root / gitdir).resolve()
    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        return gitdir.parent.parent.parent
    return root


def place_of(name: str) -> str:
    """The place a topic belongs to: `handoffs/handoff.md` in `notes`, a draft in `lan`."""
    return TOPICS.get(name) or TOPICS.get(name.split("/", 1)[0], LAN)


def topic(root: Path, name: str, old: Path | None = None, place: str | None = None) -> Path:
    """Where a tool writes NAME under ROOT: in its place when ROOT has it, else in `.scratch`. OLD is the folder whose
    `.scratch` counts, when it is not ROOT; PLACE is asked instead of the topic's own."""
    where = place or place_of(name)
    return (root / where if where != OLD and (root / where).is_dir() else (old or root) / OLD) / name


def found(root: Path, name: str, old: Path | None = None, place: str | None = None) -> Path:
    """Where NAME is now: the new place first, then `.scratch`; when it is in neither, where `topic` writes it. A
    tool that adds to a file, such as a log or the run journal, writes here, so one file is never split in two."""
    new = topic(root, name, old, place)
    before = (old or root) / OLD / name
    return before if not new.exists() and before.exists() else new


def worktree(root: Path, name: str, environ: Mapping[str, str] | None = None) -> Path:
    """The place of the worktree NAME of the checkout ROOT: per project, in one folder outside every project, so no
    copy of a project sits inside a project (#3010)."""
    return _root("data", WORKTREES_APP, environ) / WORKTREES / checkout(root).resolve().name / name


def drafts(root: Path, old: Path | None = None) -> list[Path]:
    """The folders of ROOT that hold work in progress today, `lan` and `.scratch`, each only when it is there."""
    return [folder for folder in (root / LAN, (old or root) / OLD) if folder.is_dir()]


def ignored(root: Path, path: Path) -> bool:
    """Whether Git leaves PATH out of ROOT's repository; a place that is a link is asked by its own name, as Git
    reads nothing beyond a link."""
    try:
        inside = path.relative_to(root)
    except ValueError:
        return True  # outside the repository, so never in it
    if (root / inside.parts[0]).is_symlink():
        inside = Path(inside.parts[0])
    return subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(inside)],
                          capture_output=True, check=False).returncode == 0


def own(root: Path, name: str) -> Path:
    """Where a hook under ROOT keeps Workbench's own state NAME: in the development checkout."""
    return found(checkout(root), name)


def main(argv: list[str]) -> int:
    """`state_home.py own ROOT NAME`: the path, for a shell script; `storage_places.py path` is the one people use."""
    if len(argv) != len(("own", "ROOT", "NAME")) or argv[0] != "own":
        print("usage: state_home.py own ROOT NAME", file=sys.stderr)
        return 2
    print(own(Path(argv[1]), argv[2]))
    return 0


def _root(kind: str, app: str, environ: Mapping[str, str] | None) -> Path:
    """`$XDG_<KIND>_HOME/<app>`, else `~/<default>/<app>`: an empty or relative value is ignored, as the
    XDG Base Directory spec says. Read at call time, so a test that patches the environment drives it."""
    env = os.environ if environ is None else environ
    name, default = XDG[kind]
    value = env.get(name, "")
    base = Path(value) if value and os.path.isabs(value) else Path(env.get("HOME") or Path.home()) / default
    return base / app


def cache(environ: Mapping[str, str] | None = None) -> Path:
    """Workbench's per-user cache: the GitHub read cache, the App token, the session presence files
    and the heavy lock, which heavy.sh, the presence hook text and the menu bar read by the same rule (#1670)."""
    return _root("cache", CACHE_APP, environ)


def state(environ: Mapping[str, str] | None = None) -> Path:
    """Workbench's per-user state: the catch-up, red-revert and runner-queue ledgers (#1670)."""
    return _root("state", CACHE_APP, environ)


def config(environ: Mapping[str, str] | None = None) -> Path:
    """The owner's Workbench settings: accounts.json; long-run.json joins with mac_prepare.py (#1670)."""
    return _root("config", CONFIG_APP, environ)


def long_run(environ: Mapping[str, str] | None = None) -> Path:
    """The owner's long-run settings, which `mac_prepare.py` and `run_level.py` both read (#1670)."""
    return config(environ) / "long-run.json"


def data(environ: Mapping[str, str] | None = None) -> Path:
    """Workbench's per-user data: the installed worktrees (#1670)."""
    return _root("data", CONFIG_APP, environ)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
