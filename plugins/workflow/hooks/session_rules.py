#!/usr/bin/env python3
"""SessionStart hook: in an 84codes repo, print the org rules and the rules for its languages.

Claude Code adds what this prints to the session context.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import common

RULES_DIR = common.PLUGIN_ROOT / "rules"
# A marker file at the repository root selects the rules for one language.
LANGUAGES = {"Gemfile": "ruby", "shard.yml": "crystal", "package.json": "node"}


def repo_root(cwd: str) -> Path | None:
    proc = subprocess.run(
        ["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    return Path(proc.stdout.strip()) if proc.returncode == 0 else None


def rules_for(cwd: str) -> str:
    root = repo_root(cwd)
    if root is None or not common.in_scope(common.remote_repo(str(root))):
        return ""
    names = ["org"] + [lang for marker, lang in LANGUAGES.items() if (root / marker).is_file()]
    return "\n\n".join((RULES_DIR / f"{name}.md").read_text().strip() for name in names)


def main() -> int:
    payload = json.load(sys.stdin)
    text = rules_for(payload.get("cwd") or ".")
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
