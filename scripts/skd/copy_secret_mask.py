#!/usr/bin/env python3
"""Start the secret mask in another repository's flat pinned copy, the folder `settings_hooks.VENDOR_DIR` names, which `settings_hooks.py vendor`
writes (#3212). Workbench's own hooks start `secret_mask.py` beside this file; this one runs only in that copy.

    copy_secret_mask.py check    hook mode: the client's PostToolUse JSON on stdin

The copy holds `secret_mask.py` (the mask of `packages/guardrails/`), `scan_payload.py`, the one source of the token
patterns, and the modules it imports, all beside this file. The rules are loaded when the mask asks, so a rule file that
cannot be loaded hides the text instead of showing it.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True  # a hook leaves no __pycache__ in the tree it runs from
import secret_mask  # noqa: E402  the mask, copied flat beside this file

secret_mask.rules = lambda: importlib.import_module("scan_payload")

if __name__ == "__main__":
    sys.exit(secret_mask.main(sys.argv))
