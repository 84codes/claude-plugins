#!/usr/bin/env python3
"""PostToolUse hook: after a draft PR opens in an 84codes repo, tell Claude to run the review.

Prints hook JSON with additionalContext, or nothing.
"""

from __future__ import annotations

import json
import sys

import common

DRAFT_FLAGS = ("-d", "--draft")

DRAFT_STEPS = """You opened the draft PR {url}. The 84codes workflow runs now. Do not ask the user \
to start it.
1. Run the workflow:review skill on this branch, with the PR's base branch as the base.
2. If the review ends with an Important finding that you cannot fix, leave the PR a draft. \
Tell the user the finding and stop.
3. Otherwise the skill commits and pushes the fixes and marks the head commit reviewed.
4. Run `gh pr ready {number} -R {slug}`. Copilot reviews it, and Claude Approvals decides \
if a human must approve."""


def created_draft(payload: dict) -> tuple[common.Repo, str, str] | None:
    """Return (repo, number, url) when the Bash call opened a draft PR in an 84codes repo."""
    if payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command", "")
    cwd = payload.get("cwd") or "."
    drafts = [
        seg
        for seg, _ in common.segments(command, cwd)
        if common.gh_pr(seg, "create") and any(arg in DRAFT_FLAGS for arg in seg)
    ]
    if not drafts:
        return None
    response = payload.get("tool_response") or {}
    output = response.get("stdout", "") if isinstance(response, dict) else str(response)
    found = common.pr_url(output)
    if not found or not common.in_scope(found[0]):
        return None
    repo, number = found
    return repo, number, f"https://github.com/{'/'.join(repo)}/pull/{number}"


def main() -> int:
    found = created_draft(json.load(sys.stdin))
    if not found:
        return 0
    repo, number, url = found
    context = DRAFT_STEPS.format(url=url, number=number, slug="/".join(repo))
    output = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
