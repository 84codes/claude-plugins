#!/usr/bin/env python3
"""Mark the pushed head commit of the current branch as reviewed in the local review marker."""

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


def mark(cwd: str, rounds: int, fixed: int) -> str:
    sha = head_to_mark(cwd)
    description = f"Workflow review: {rounds} round(s), {fixed} Important finding(s) fixed"
    path = common.mark(cwd, sha, description)
    return f"Marked {sha[:7]} as reviewed in {path}: {description}"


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
