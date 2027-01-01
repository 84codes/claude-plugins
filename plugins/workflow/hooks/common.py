"""Shared helpers for the workflow hooks and the review skill."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path
from typing import NamedTuple

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
# The review marker is a file in the git directory, so the hooks can read it without a GitHub call.
# /ship blocks GitHub calls other than its own while it watches a PR.
MARKER_NAME = "claude-review"
# The active (not archived) orgs in the 84codes GitHub enterprise, in lower case.
OWNERS = {"84codes", "84ops", "cloudamqp", "lavinmq"}

API_FIELD_FLAGS = ("-f", "-F", "--raw-field", "--field", "--input")
API_VALUE_FLAGS = ("-H", "--header", "-q", "--jq", "-t", "--template", "-p", "--preview")
API_VALUE_FLAGS += ("--hostname", "--cache")

# mark_reviewed.py writes this line in the PR body.
REVIEW_NOTE = re.compile(
    r"\s*^<!-- workflow-review: ([0-9a-f]{40}) [^>\n]*-->[ \t]*$", re.MULTILINE
)

Repo = tuple[str, str]


class Pull(NamedTuple):
    number: str
    draft: bool
    base: str
    body: str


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


def in_scope(repo: Repo | None) -> bool:
    return repo is not None and repo[0] in OWNERS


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
        # An apostrophe in a heredoc, such as a commit message, is not a shell quote.
        return re.sub(r"[;&|\n]+", " ; ", joined).split()


def segments(command: str, cwd: str) -> list[tuple[list[str], str]]:
    """Split a shell command into simple commands, each with the directory it runs in."""
    out, current, directory = [], [], cwd
    for tok in [*tokens(command), ";"]:
        if tok and set(tok) <= set(";&|\n"):
            while current and re.match(r"^[A-Za-z_]\w*=", current[0]):
                current.pop(0)
            if len(current) > 1 and current[0].lstrip("(") == "cd":
                directory = str(Path(directory) / Path(current[1]).expanduser())
                if not Path(directory).is_dir():
                    # A hook gets the directory that the shell ends in, so `cd sub` is done already.
                    directory = cwd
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


def gh_pr(seg: list[str], sub: str) -> bool:
    return seg[:3] == ["gh", "pr", sub]


def gh_api_post(seg: list[str]) -> str | None:
    """The path of a `gh api` call that sends a POST, without the leading slash, or None."""
    if seg[:2] != ["gh", "api"]:
        return None
    path, method, has_fields = None, None, False
    args = iter(seg[2:])
    for arg in args:
        name, _, value = arg.partition("=")
        if arg in ("-X", "--method"):
            method = next(args, "")
        elif name == "--method":
            method = value
        elif arg.startswith("-X"):
            method = arg[2:]
        elif name in API_FIELD_FLAGS or arg[:2] in ("-f", "-F"):
            has_fields = True
            if arg in API_FIELD_FLAGS:
                next(args, None)
        elif arg in API_VALUE_FLAGS:
            next(args, None)
        elif not arg.startswith("-") and path is None:
            path = arg.removeprefix("/")
    # gh sends a POST when the call has fields and no method.
    is_post = method.upper() == "POST" if method else has_fields
    return path if is_post else None


def api_repo(owner: str, name: str, directory: str) -> Repo | None:
    """The repository in a `gh api` path. gh fills in {owner} and {repo} from the checkout."""
    if (owner, name) == ("{owner}", "{repo}"):
        return remote_repo(directory)
    return owner.lower(), name.lower()


def api_created_pr(seg: list[str], output: str, directory: str) -> tuple[Repo | None, str] | None:
    """The PR that a `gh api repos/O/R/pulls` call opened. The output must name it."""
    match = re.fullmatch(r"repos/([^/]+)/([^/]+)/pulls", gh_api_post(seg) or "")
    if not match:
        return None
    # With --jq, the output can be only the PR number.
    number = re.search(r"^\d+$", output, re.MULTILINE)
    found = pr_url(output)
    if not found and not number:
        return None
    if found:
        return found
    return api_repo(match.group(1), match.group(2), directory), number.group()


def api_ready_pr(seg: list[str], directory: str) -> tuple[Repo | None, str] | None:
    """The PR that a cloud session marks ready. `gh pr ready` does not work there."""
    path = gh_api_post(seg) or ""
    match = re.fullmatch(r"repos/([^/]+)/([^/]+)/pulls/(\d+)/ccr/ready_for_review", path)
    if not match:
        return None
    return api_repo(match.group(1), match.group(2), directory), match.group(3)


def api_pr_info(repo: Repo, number: str, directory: str) -> tuple[str, bool]:
    """Return (head commit, is draft) over REST, which also works in a cloud session."""
    path = f"repos/{'/'.join(repo)}/pulls/{number}"
    sha, draft = run(["gh", "api", path, "--jq", '"\\(.head.sha) \\(.draft)"'], directory).split()
    return sha, draft == "true"


def git_config(directory: str, key: str) -> str:
    return run(["git", "config", "--default", "", "--get", key], directory)


def pushed_branch(directory: str) -> tuple[str, str]:
    """Return (branch, commit) of the current branch on the remote. Both are empty before a push.

    It asks the remote, because a clone of 1 branch has no tracking refs for the other branches.
    A branch made from origin/main can have main as its upstream, so its own name goes first.
    """
    head = run(["git", "rev-parse", "HEAD"], directory)
    local = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], directory)
    remote = git_config(directory, f"branch.{local}.remote").strip(".") or "origin"
    upstream = git_config(directory, f"branch.{local}.merge").removeprefix("refs/heads/")
    refs = [f"refs/heads/{name}" for name in (local, upstream) if name]
    found = run(["git", "ls-remote", remote, *refs], directory)
    heads = {
        ref.removeprefix("refs/heads/"): sha for sha, ref in map(str.split, found.splitlines())
    }
    names = [name for name in (local, upstream) if name in heads]
    branch = next((name for name in names if heads[name] == head), names[0] if names else "")
    return branch, heads.get(branch, "")


def open_pr(repo: Repo, branch: str, directory: str) -> Pull | None:
    """The open PR for a branch of the repository."""
    query = ["-f", "state=open", "-f", f"head={repo[0]}:{branch}"]
    jq = '.[0] // empty | "\\(.number) \\(.draft) \\(.base.ref)\\n\\(.body // "")"'
    path = f"repos/{'/'.join(repo)}/pulls"
    found = run(["gh", "api", "-X", "GET", path, *query, "--jq", jq], directory)
    if not found:
        return None
    head, _, body = found.partition("\n")
    number, draft, base = head.split()
    return Pull(number, draft == "true", base, body)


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


def git_checkout(directory: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", directory, "rev-parse", "--git-dir"], capture_output=True, text=True
    )
    return proc.returncode == 0


def marker_path(directory: str) -> Path:
    """The review marker file of the repository, shared by all its git worktrees."""
    return Path(directory) / run(["git", "rev-parse", "--git-common-dir"], directory) / MARKER_NAME


def reviewed(directory: str) -> set[str]:
    """The commits that the workflow review marked in this checkout."""
    if not Path(directory).is_dir() or not git_checkout(directory):
        # A PR given by URL can go ready from any directory. No checkout means no review mark.
        return set()
    path = marker_path(directory)
    if not path.is_file():
        return set()
    return {line.split()[0] for line in path.read_text().splitlines() if line.strip()}


def mark(directory: str, sha: str, note: str) -> Path:
    path = marker_path(directory)
    with path.open("a") as marker:
        marker.write(f"{sha} {note}\n")
    return path
