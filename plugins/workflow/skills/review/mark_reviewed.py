#!/usr/bin/env python3
"""Mark the pushed head commit of the current branch as reviewed.

Adds it to the local review marker, and sets a commit status that a repository can require
before a merge.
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
    upstream = common.run(["git", "rev-parse", "@{upstream}"], cwd)
    if upstream != sha:
        raise common.GhError(f"HEAD {sha[:7]} is not pushed (upstream is at {upstream[:7]})")
    return sha


def set_status(cwd: str, sha: str, description: str) -> str:
    """Set the commit status and return a line about the result. A failure is not fatal."""
    repo = common.remote_repo(cwd)
    if not common.in_scope(repo):
        return "No commit status: the repository is outside the 84codes orgs"
    path = f"repos/{'/'.join(repo)}/statuses/{sha}"
    fields = {
        "state": "success",
        "context": common.STATUS_CONTEXT,
        "description": description,
    }
    args = [arg for name, value in fields.items() for arg in ("-f", f"{name}={value}")]
    try:
        common.run(["gh", "api", "-X", "POST", path, *args, "--silent"], cwd)
    except common.GhError as err:
        return (
            f"NOT SET: the commit status {common.STATUS_CONTEXT}. A repository that requires it "
            f"blocks the merge. Run this script again when the cause is fixed: {err}"
        )
    return f"Set the commit status {common.STATUS_CONTEXT}"


def mark(cwd: str, rounds: int, fixed: int) -> str:
    sha = head_to_mark(cwd)
    description = f"Workflow review: {rounds} round(s), {fixed} Important finding(s) fixed"
    path = common.mark(cwd, sha, description)
    status = set_status(cwd, sha, description)
    return f"Marked {sha[:7]} as reviewed in {path}: {description}\n{status}"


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
