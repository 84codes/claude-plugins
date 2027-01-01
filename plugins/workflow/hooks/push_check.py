#!/usr/bin/env python3
"""PostToolUse hook: after a push to a ready PR, ask for a new review when the fixes are large.

Small fixes after ready need no new review. The hook counts the lines in the PR's diff that the
reviewed diff did not have, so a rebase, a merge of the base branch or a rename does not count.
It also runs after a failed call, because a push can succeed before a later command fails.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import common

# Fixes after ready are small: about 1 in 3 reviewed PRs gets more than this many lines.
MAX_UNREVIEWED_LINES = 25

TEXT = """You pushed to {url}, which is ready. {lines} changed lines in it came after the last \
workflow review, on {sha}. The limit is {limit}. If this push is a step of a workflow:review run, \
finish that run. Otherwise, push the other fixes that you already have, and then run the \
workflow:review skill with the args `since {sha} origin/{base}`. It reviews only the changes after \
that commit. Leave the PR ready meanwhile. If the review ends with an Important finding that you \
cannot fix, run `gh pr ready {url} --undo` (in a cloud session, \
`gh api -X POST repos/{slug}/pulls/{number}/ccr/convert_to_draft`) and tell the user."""


def push_directory(seg: list[str], directory: str) -> str | None:
    """The directory that a `git push` runs in, or None for another command."""
    words = [word.strip("()") for word in seg]
    if "git" not in words:
        return None
    # The command can follow a word such as `then` or `timeout 60`.
    args = iter(words[words.index("git") + 1 :])
    for arg in args:
        if arg == "-C":
            directory = str(Path(directory) / Path(next(args, "")).expanduser())
        elif arg == "-c":
            next(args, None)
        elif not arg.startswith("-"):
            return directory if arg == "push" else None
    return None


def pr_lines(repo: common.Repo, base: str, commit: str, cwd: str) -> Counter:
    """The added and removed lines of a PR with this head commit."""
    path = f"repos/{'/'.join(repo)}/compare/{base}...{commit}"
    lines = Counter()
    for file in json.loads(common.run(["gh", "api", path], cwd))["files"]:
        if "patch" in file:
            lines.update(line for line in file["patch"].split("\n") if line[:1] in ("+", "-"))
        else:
            # GitHub leaves out a very large patch. Then the number of changed lines must do.
            lines[file["filename"]] += file["changes"]
    return lines


def check(cwd: str) -> str | None:
    """Return the text for Claude after a push from this directory, or None."""
    repo = common.remote_repo(cwd)
    if not common.in_scope(repo):
        return None
    head = common.run(["git", "rev-parse", "HEAD"], cwd)
    marked = common.reviewed(cwd)
    if head in marked:
        return None
    branch, pushed = common.pushed_branch(cwd)
    if pushed != head:
        return None
    pull = common.open_pr(repo, branch, cwd)
    if pull is None or pull.draft:
        return None
    # The note is the only trace of a review that ran in another checkout. The local marker is the
    # only trace when the note could not be written.
    note = common.REVIEW_NOTE.search(pull.body)
    recent = common.run(["git", "rev-list", "--max-count=250", "HEAD"], cwd).split()
    last_marked = next((sha for sha in recent if sha in marked), None)
    candidates = {sha for sha in (note and note.group(1), last_marked) if sha}
    if not candidates or head in candidates:
        # With no review at all, ready_check.py asked for one when the PR went ready.
        return None
    new = pr_lines(repo, pull.base, head, cwd)
    unseen = {sha: new - pr_lines(repo, pull.base, sha, cwd) for sha in candidates}
    lines, sha = min((sum(left.values()), sha) for sha, left in unseen.items())
    if lines <= MAX_UNREVIEWED_LINES:
        return None
    slug = "/".join(repo)
    return TEXT.format(
        url=f"https://github.com/{slug}/pull/{pull.number}",
        slug=slug,
        number=pull.number,
        lines=lines,
        sha=sha,
        base=pull.base,
        limit=MAX_UNREVIEWED_LINES,
    )


def evaluate(payload: dict) -> list[str]:
    if payload.get("tool_name") != "Bash":
        return []
    command = (payload.get("tool_input") or {}).get("command", "")
    segments = common.segments(command, payload.get("cwd") or ".")
    if any(common.gh_pr(seg, "ready") or common.api_ready_pr(seg, cwd) for seg, cwd in segments):
        # ready_check.py checks the head commit in this case.
        return []
    directories = dict.fromkeys(push_directory(seg, directory) for seg, directory in segments)
    return [text for cwd in directories if cwd and (text := check(cwd))]


def main() -> int:
    payload = json.load(sys.stdin)
    try:
        texts = evaluate(payload)
    except (common.GhError, OSError) as err:
        texts = [
            "The workflow push check could not count the lines that changed since the last "
            f"workflow review: {err}\nIf the PR is ready and more than about "
            f"{MAX_UNREVIEWED_LINES} lines changed since then, run the workflow:review skill again."
        ]
    if texts:
        context = "\n".join(texts)
        event = payload.get("hook_event_name", "PostToolUse")
        output = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
