#!/usr/bin/env python3
"""PreToolUse hook: in listed repos, a PR goes ready only after the workflow review.

Blocks `gh pr create` without --draft, and `gh pr ready` when the PR's head commit has no
successful claude-review/local status. Exit 0 lets the call run. Exit 2 blocks it, and
Claude reads stderr.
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
    """Return the reason to block one simple command, or None."""
    ready, create = common.gh_pr(seg, "ready"), common.gh_pr(seg, "create")
    if not (ready or create):
        return None
    if ready and common.has_flag(seg, ("--undo",)):
        return None
    if create and any(arg in DRAFT_FLAGS for arg in seg):
        return None
    repo = common.target_repo(seg, directory)
    if not common.is_listed(repo):
        return None
    slug = "/".join(repo)
    if create:
        return (
            f"{slug} uses the 84codes workflow: open the PR as a draft (add --draft). "
            "The workflow review runs on the draft, then the PR goes ready."
        )
    sha, state = review_state(repo, pr_selector(seg), directory)
    if state == "success":
        return None
    return (
        f"{slug}: the head commit {sha[:7]} has no successful {common.STATUS_CONTEXT} status "
        f"(found: {state}). Run the workflow:review skill on this branch. It marks the head "
        "commit when the review is done. A push after the review needs a new review."
    )


def evaluate(payload: dict) -> list[str]:
    if payload.get("tool_name") != "Bash":
        return []
    command = (payload.get("tool_input") or {}).get("command", "")
    cwd = payload.get("cwd") or "."
    reasons = []
    for seg, directory in common.segments(command, cwd):
        reason = check(seg, directory)
        if reason:
            reasons.append(reason)
    return reasons


def main() -> int:
    payload = json.load(sys.stdin)
    try:
        reasons = evaluate(payload)
    except (common.GhError, OSError) as err:
        reasons = [f"workflow ready gate could not check the review status: {err}"]
    if not reasons:
        return 0
    print("\n".join(reasons), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
