"""Where a push may write on a remote: a branch, a tag, or a mark that holds no work (#3359).

A ref outside `refs/heads/` and `refs/tags/` is in no branch list, search or page of GitHub, so work pushed there is
forgotten. The raw-command guard refuses such a typed push, and the `pre-push` hook (`pre_push.py`) refuses it from
any script; deleting such a ref passes, since that is how one is resolved. The marks below are no work: a gate that
passed (`owed_gates.py`), a commit a remote train gate runs on, deleted after it (`train_remote.py`), and a pinned
upstream commit.
"""

from __future__ import annotations

SHOWN = ("refs/heads/", "refs/tags/")
MARKS = ("refs/skd-passed/", "refs/skd-train-gate/", "refs/upstream-pins/")
USAGE = "push a visible branch (refs/heads/...) or open a pull request (#3359)"


def hidden(ref: str) -> bool:
    """Whether a push to the remote ref `ref` would keep work where GitHub shows it nowhere."""
    return ref.startswith("refs/") and not ref.startswith(SHOWN + MARKS)


def destination(refspec: str) -> str:
    """The remote ref a typed push refspec writes, "" for a delete (`:dst`): `src:dst`, else `src` itself."""
    source, colon, target = refspec.lstrip("+").partition(":")
    if colon and not source:
        return ""
    return target if colon else source
