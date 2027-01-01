#!/usr/bin/env python3
"""Mark the pushed head commit of the current branch as reviewed.

Adds it to the local review marker, and to the PR body, so that a repository can require the
review before a merge.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hooks"))

import common  # noqa: E402


def head_to_mark(cwd: str) -> str:
    """Return the head commit, or raise GhError when the head is not ready to mark."""
    dirty = common.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd)
    if dirty:
        raise common.GhError(f"the working tree has uncommitted changes:\n{dirty}")
    sha = common.run(["git", "rev-parse", "HEAD"], cwd)
    _, pushed = common.pushed_branch(cwd)
    if pushed != sha:
        raise common.GhError(
            f"HEAD {sha[:7]} is not pushed (the remote is at {pushed[:7] or 'no commit'})"
        )
    return sha


def note_in_pr(cwd: str, sha: str, description: str) -> str:
    """Write the reviewed commit in the PR body, and return a line about the result.

    A GitHub workflow in the repository can read it and set a commit status. Claude can't set the
    status itself, because cloud sessions refuse that call. A failure is not fatal.
    """
    repo = common.remote_repo(cwd)
    if not common.in_scope(repo):
        return "No note in the PR body: the repository is outside the 84codes orgs"
    try:
        branch, _ = common.pushed_branch(cwd)
        pull = common.open_pr(repo, branch, cwd)
        if pull is None:
            raise common.GhError(f"no open PR for the branch {branch}")
        rest = common.REVIEW_NOTE.sub("", pull.body).rstrip()
        body = f"{rest}\n\n<!-- workflow-review: {sha} {description} -->"
        path = f"repos/{'/'.join(repo)}/pulls/{pull.number}"
        patch = ["-X", "PATCH", path, "-f", f"body={body}", "--silent"]
        try:
            common.run(["gh", "api", *patch], cwd)
        except common.GhError as err:
            # The error repeats the command, and the body would hide the cause.
            raise common.GhError(str(err).replace(body, "...")) from None
    except common.GhError as err:
        return (
            "NOT SET: the note in the PR body. A repository that requires the review blocks the "
            f"merge. Run this script again when the cause is fixed: {err}"
        )
    return f"Wrote the reviewed commit in the body of PR {pull.number}"


def mark(cwd: str, rounds: int, fixed: int) -> str:
    sha = head_to_mark(cwd)
    description = f"{rounds} round(s), {fixed} Important finding(s) fixed"
    path = common.mark(cwd, sha, description)
    note = note_in_pr(cwd, sha, description)
    return f"Marked {sha[:7]} as reviewed in {path}: {description}\n{note}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, required=True)
    parser.add_argument("--fixed", type=int, required=True)
    args = parser.parse_args()
    try:
        print(mark(".", args.rounds, args.fixed))
    except common.GhError as err:
        print(f"Not marked: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
