#!/usr/bin/env python3
"""SessionStart hook: print the PR description rules and log how the session started.

Claude Code adds what this prints to the session context.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

RULES = Path(__file__).resolve().parent.parent / "pr-descriptions.md"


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
    print(RULES.read_text(), end="")
    log_start(json.load(sys.stdin))
    return 0


if __name__ == "__main__":
    sys.exit(main())
