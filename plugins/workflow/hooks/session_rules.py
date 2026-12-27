#!/usr/bin/env python3
"""SessionStart hook: in an 84codes repo, print the org rules and the rules for its languages.

Claude Code adds what this prints to the session context.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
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


def log_start(payload: dict) -> None:
    # A session without the rules and without a line here means that the hook did not run.
    data_dir = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data_dir:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    line = f"{now} {payload.get('source')} {payload.get('session_id')}\n"
    try:
        with (Path(data_dir) / "session-start.log").open("a") as log:
            log.write(line)
    except OSError as err:
        print(f"session-start.log: {err}", file=sys.stderr)


def main() -> int:
    payload = json.load(sys.stdin)
    text = rules_for(payload.get("cwd") or ".")
    if text:
        print(text)
    log_start(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
