"""Shared helpers for the workflow hooks and the review skill."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPOS_FILE = PLUGIN_ROOT / "repos.txt"
STATUS_CONTEXT = "claude-review/local"

Repo = tuple[str, str]


class GhError(Exception):
    """A gh or git call failed."""


def run(cmd: list[str], cwd: str = ".", timeout: float = 20) -> str:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise GhError(f"`{' '.join(cmd)}` failed in {cwd}: {err}") from err
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise GhError(f"`{' '.join(cmd)}` failed in {cwd}: {detail}")
    return proc.stdout.strip()


def listed_repos(path: Path = REPOS_FILE) -> set[Repo]:
    repos = set()
    for line in path.read_text().splitlines():
        slug = parse_slug(line.split("#", 1)[0].strip())
        if slug:
            repos.add(slug)
    return repos


def is_listed(repo: Repo | None, path: Path = REPOS_FILE) -> bool:
    return repo is not None and repo in listed_repos(path)


def parse_slug(slug: str | None) -> Repo | None:
    if not slug:
        return None
    parts = slug.rstrip("/").removesuffix(".git").split("/")
    if len(parts) < 2 or not parts[-2] or not parts[-1]:
        return None
    return parts[-2].lower(), parts[-1].lower()


def remote_repo(directory: str) -> Repo | None:
    """Resolve the repository the way gh does: upstream, then github, then origin."""
    for remote in ("upstream", "github", "origin"):
        proc = subprocess.run(
            ["git", "-C", directory, "remote", "get-url", remote],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            # The last 2 path parts, so an SSH host alias such as github-work: also works.
            return parse_slug(re.split(r"[:/]", proc.stdout.strip(), maxsplit=1)[-1])
    return None


def pr_url(text: str) -> tuple[Repo, str] | None:
    match = re.search(r"https://github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)", text)
    if not match:
        return None
    return (match.group(1).lower(), match.group(2).lower()), match.group(3)


def tokens(command: str) -> list[str]:
    joined = command.replace("\\\n", " ")
    try:
        lexer = shlex.shlex(joined, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        # shlex drops the newline together with a # comment, which joins two commands.
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return joined.replace("\n", " ; ").split()


def segments(command: str, cwd: str) -> list[tuple[list[str], str]]:
    """Split a shell command into simple commands, each with the directory it runs in."""
    out, current, directory = [], [], cwd
    for tok in [*tokens(command), ";"]:
        if tok and set(tok) <= set(";&|\n"):
            while current and re.match(r"^[A-Za-z_]\w*=", current[0]):
                current.pop(0)
            if current[:1] == ["cd"] and len(current) > 1:
                directory = str(Path(directory) / Path(current[1]).expanduser())
            elif current:
                out.append((current, directory))
            current = []
        else:
            current.append(tok)
    return out


def flag_value(args: list[str], names: tuple[str, ...]) -> str | None:
    for i, arg in enumerate(args):
        for name in names:
            if arg == name and i + 1 < len(args):
                return args[i + 1]
            if name.startswith("--") and arg.startswith(name + "="):
                return arg[len(name) + 1 :]
    return None


def has_flag(args: list[str], names: tuple[str, ...]) -> bool:
    return any(arg in names or arg.split("=", 1)[0] in names for arg in args)


def gh_pr(seg: list[str], sub: str) -> bool:
    return seg[:3] == ["gh", "pr", sub]


def target_repo(seg: list[str], directory: str) -> Repo | None:
    """The repository a gh pr command acts on: -R, then a PR URL, then the checkout."""
    slug = parse_slug(flag_value(seg, ("-R", "--repo")))
    if slug:
        return slug
    for arg in seg[3:]:
        found = pr_url(arg)
        if found:
            return found[0]
    return remote_repo(directory)
