#!/usr/bin/env python3
"""PreToolUse hook: in an 84codes repo, warn Claude when a PR goes ready without the review.

Warns on `gh pr create` without --draft, and on `gh pr ready` when the PR's head commit has
no successful claude-review/local status. It never blocks the call: the warning reaches
Claude as additionalContext and the command runs.
"""

from __future__ import annotations

import json
import sys

import common

DRAFT_FLAGS = ("-d", "--draft")
VALUE_FLAGS = ("-R", "--repo")


def pr_selector(seg: list[str]) -> str | None:
    args = seg[3:]
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in VALUE_FLAGS:
            skip = True
        elif not arg.startswith("-"):
            return arg
    return None


def review_state(repo: common.Repo, selector: str | None, directory: str) -> tuple[str, str]:
    """Return (head commit, state of claude-review/local on it, or "missing")."""
    slug = "/".join(repo)
    # gh refuses --repo without a PR argument, so a bare `gh pr ready` uses the checkout's branch.
    view = ["gh", "pr", "view", *([selector, "-R", slug] if selector else [])]
    sha = common.run([*view, "--json", "headRefOid", "--jq", ".headRefOid"], directory)
    jq = f'[.statuses[] | select(.context == "{common.STATUS_CONTEXT}") | .state][0] // "missing"'
    state = common.run(["gh", "api", f"repos/{slug}/commits/{sha}/status", "--jq", jq], directory)
    return sha, state


def check(seg: list[str], directory: str) -> str | None:
    """Return the warning for one simple command, or None."""
    ready, create = common.gh_pr(seg, "ready"), common.gh_pr(seg, "create")
    if not (ready or create):
        return None
    if ready and "--undo" in seg:
        return None
    if create and any(arg in DRAFT_FLAGS for arg in seg):
        return None
    repo = common.target_repo(seg, directory)
    if not common.in_scope(repo):
        return None
    slug = "/".join(repo)
    if create:
        return (
            f"{slug}: this PR opens ready, not as a draft, so the workflow review did not run. "
            "Run the workflow:review skill on it now. Next time, open the PR with --draft."
        )
    sha, state = review_state(repo, pr_selector(seg), directory)
    if state == "success":
        return None
    return (
        f"{slug}: the head commit {sha[:7]} has no successful {common.STATUS_CONTEXT} status "
        f"(found: {state}), so the PR goes ready without the workflow review. Tell the user, "
        "and offer to run the workflow:review skill on this branch."
    )


def evaluate(payload: dict) -> list[str]:
    if payload.get("tool_name") != "Bash":
        return []
    command = (payload.get("tool_input") or {}).get("command", "")
    cwd = payload.get("cwd") or "."
    warnings = []
    for seg, directory in common.segments(command, cwd):
        warning = check(seg, directory)
        if warning:
            warnings.append(warning)
    return warnings


def main() -> int:
    payload = json.load(sys.stdin)
    try:
        warnings = evaluate(payload)
    except (common.GhError, OSError) as err:
        warnings = [f"The workflow ready check could not read the review status: {err}"]
    if warnings:
        context = "\n".join(warnings)
        output = {
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}
        }
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
