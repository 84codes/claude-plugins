#!/usr/bin/env python3
"""PostToolUse hook: tell Claude to fix a pull request body that skips the PR template.

The hook runs after the tool call. A PreToolUse hook on Bash stops /steward from starting.
Exit 0 says nothing. Exit 2 shows stderr to Claude.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

# The active (not archived) orgs in the 84codes GitHub enterprise, in lower case.
OWNERS = {"84codes", "84ops", "cloudamqp", "lavinmq"}
ORG_TEMPLATE_REPO = ".github"
ENTERPRISE_DEFAULT_OWNER = "84codes"
TEMPLATE_DIRS = (".github", "", "docs")
TEMPLATE_NAME = "pull_request_template.md"
RAW_URL = "https://raw.githubusercontent.com/{owner}/{repo}/HEAD/{path}"
# Raw URLs match case exactly, so try the two spellings GitHub documents.
RAW_NAMES = (TEMPLATE_NAME, "PULL_REQUEST_TEMPLATE.md")
# Set to False after one failure, so a host that drops traffic costs one timeout, not three.
RAW_REACHABLE = True
GUIDANCE_PREFIX_MIN = 20
GUIDANCE_PREFIX_MAX = 40
# All lookups share one budget that ends before the 60 s hook timeout in hooks.json.
DEADLINE = time.monotonic() + 45

Fetch = Callable[[str, str, str], Optional[str]]


class TemplateLookupError(Exception):
    """The template lookup failed for a reason other than "not found"."""


def gh_api(path: str, raw: bool = False) -> str | None:
    cmd = ["gh", "api", path]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw"]
    timeout = min(20, remaining_time(f"`gh api {path}`"))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode == 0:
        return proc.stdout
    if "404" in proc.stderr or "Not Found" in proc.stdout + proc.stderr:
        return None
    raise TemplateLookupError(
        f"`gh api {path}` failed: {proc.stderr.strip() or proc.stdout.strip()}"
    )


def remaining_time(what: str) -> float:
    remaining = DEADLINE - time.monotonic()
    if remaining <= 0:
        raise TemplateLookupError(f"no time left for {what}")
    return remaining


def fetch_raw(owner: str, repo: str, directory: str) -> str | None:
    """Read a public repository's template without auth. Raise OSError when unreachable."""
    for name in RAW_NAMES:
        path = f"{directory}/{name}".lstrip("/")
        url = RAW_URL.format(owner=owner, repo=repo, path=path)
        try:
            timeout = min(10, remaining_time(url))
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.read().decode()
        except urllib.error.HTTPError as err:
            err.close()
            if err.code != 404:
                raise
    return None


def fetch_template(owner: str, repo: str, directory: str) -> str | None:
    """Return the template in one directory of a repository, matched without case."""
    global RAW_REACHABLE
    if repo == ORG_TEMPLATE_REPO and RAW_REACHABLE:
        # The org repo is public, so cloud sessions can read it without attaching it.
        try:
            return fetch_raw(owner, repo, directory)
        except OSError:
            RAW_REACHABLE = False
    listing = gh_api(f"repos/{owner}/{repo}/contents/{directory}".rstrip("/"))
    if listing is None:
        return None
    entries = json.loads(listing)
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if entry.get("type") == "file" and entry.get("name", "").lower() == TEMPLATE_NAME:
            return gh_api(f"repos/{owner}/{repo}/contents/{entry['path']}", raw=True)
    return None


def local_template(owner: str, repo: str, cwd: str) -> tuple[bool, str | None]:
    """Return (checkout found, template) from a local checkout of the repository."""
    proc = subprocess.run(
        ["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    remote = remote_repo(cwd) if proc.returncode == 0 else None
    if remote is None or (remote[0].lower(), remote[1].lower()) != (owner, repo):
        return False, None
    root = Path(proc.stdout.strip())
    for directory in TEMPLATE_DIRS:
        folder = root / directory
        if not folder.is_dir():
            continue
        for entry in sorted(folder.iterdir()):
            if entry.is_file() and entry.name.lower() == TEMPLATE_NAME:
                return True, entry.read_text()
    return True, None


def find_template(owner: str, repo: str, cwd: str, fetch: Fetch) -> str | None:
    """The repository's own template, else the org default, else the enterprise default."""
    checkout, text = local_template(owner, repo, cwd)
    if text is not None:
        return text
    for directory in () if checkout else TEMPLATE_DIRS:
        text = fetch(owner, repo, directory)
        if text is not None:
            return text
    if repo == ORG_TEMPLATE_REPO:
        return None
    for default_owner in dict.fromkeys((owner, ENTERPRISE_DEFAULT_OWNER)):
        for directory in TEMPLATE_DIRS:
            text = fetch(default_owner, ORG_TEMPLATE_REPO, directory)
            if text is not None:
                return text
    return None


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def quote_free_prefix(line: str) -> str:
    """Leading text of a line, cut before quotes that shell escaping can change."""
    return normalize(re.split(r"['\"`\\$]", line)[0])[:GUIDANCE_PREFIX_MAX]


def guidance_prefix(line: str) -> str | None:
    prefix = quote_free_prefix(line)
    return prefix if len(prefix) >= GUIDANCE_PREFIX_MIN else None


def template_rules(template: str) -> tuple[list[str], list[str], list[str]]:
    """Return (headings that must appear, guidance text and comment starts that must not)."""
    headings, leftovers, comments = [], [], []
    for line in strip_comments(template).splitlines():
        line = line.strip()
        heading = re.match(r"^#{1,6}\s+(.+)$", line)
        if heading:
            headings.append(normalize(heading.group(1)))
        elif re.match(r"^(_[^_].*_|\*[^*].*\*)$", line) and (prefix := guidance_prefix(line[1:])):
            leftovers.append(prefix)
    for comment in re.findall(r"<!--(.*?)-->", template, flags=re.S):
        first = next((s.strip() for s in comment.splitlines() if s.strip()), "")
        if prefix := guidance_prefix(first):
            leftovers.append(prefix)
        # A short comment has no guidance prefix, so match it against the body's comments.
        if start := quote_free_prefix(first):
            comments.append(start)
    return headings, leftovers, comments


def problems(body: str, template: str) -> list[str]:
    text = normalize(body)
    headings, leftovers, comments = template_rules(template)
    found = [
        f"missing heading: {h}" for h in headings if not re.search(r"#{1,6} " + re.escape(h), text)
    ]
    # A body in $'...' or in JSON keeps line breaks as \n, so skip those at a comment's start.
    kept = [
        normalize(re.sub(r"^(?:\s|\\[nrt])+", "", c))
        for c in re.findall(r"<!--(.*?)-->", body, flags=re.S)
    ]
    left = [g for g in leftovers if g in text]
    left += [c for c in comments if any(k.startswith(c) for k in kept)]
    found += [f"template text left in: {g}..." for g in dict.fromkeys(left)]
    return found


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


def segments(command: str) -> list[list[str]]:
    out, current = [], []
    for tok in tokens(command):
        if tok and set(tok) <= set(";&|\n"):
            out.append(current)
            current = []
        else:
            current.append(tok)
    out.append(current)
    return [s for s in out if s]


# gh pr options that take no value, so the token after one is not that option's value.
BOOLEAN_FLAGS = {
    "-d",
    "--draft",
    "-e",
    "--editor",
    "-f",
    "--fill",
    "--fill-first",
    "--fill-verbose",
    "-w",
    "--web",
    "--dry-run",
    "--no-maintainer-edit",
}


def takes_value(arg: str) -> bool:
    is_option = arg.startswith("--") or (len(arg) == 2 and arg.startswith("-"))
    return is_option and "=" not in arg and arg not in BOOLEAN_FLAGS


def flag_value(args: list[str], names: tuple[str, ...]) -> str | None:
    for i, arg in enumerate(args):
        # An option's value is not a flag, e.g. the title in --title '-F flag support'.
        is_value = i > 0 and takes_value(args[i - 1])
        for name in names:
            if arg == name and i + 1 < len(args):
                return args[i + 1]
            if name.startswith("--") and arg.startswith(name + "="):
                return arg[len(name) + 1 :]
            # gh also takes a short flag's value attached: -R84codes/foo or -R=84codes/foo.
            attached = not name.startswith("--") and arg.startswith(name) and len(arg) > len(name)
            if attached and not is_value:
                return arg[len(name) :].removeprefix("=")
    return None


def parse_slug(slug: str | None) -> tuple[str, str] | None:
    if not slug:
        return None
    parts = slug.rstrip("/").removesuffix(".git").split("/")
    return (parts[-2], parts[-1]) if len(parts) >= 2 else None


def remote_repo(directory: str) -> tuple[str, str] | None:
    """Resolve the repository the way gh does: upstream, then github, then origin."""
    for remote in ("upstream", "github", "origin"):
        proc = subprocess.run(
            ["git", "-C", directory, "remote", "get-url", remote],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            url = re.sub(r"^.*github\.com[:/]", "", proc.stdout.strip())
            return parse_slug(url)
    return None


def read_file(path: str, cwd: str) -> str:
    full = Path(cwd) / Path(path).expanduser()
    return full.read_text() if full.is_file() else ""


def gone(path: str | None, cwd: str) -> bool:
    """True when a named body file is missing, for example because the command deleted it."""
    return bool(path) and path != "-" and not (Path(cwd) / Path(path).expanduser()).is_file()


class Call:
    """One pull request write found in a tool call."""

    def __init__(self, body: str, repo: tuple[str, str] | None, cwd: str = "."):
        self.body = body
        self.repo = repo
        self.cwd = cwd


def pr_url_repo(args: list[str]) -> tuple[str, str] | None:
    for arg in args:
        url = re.match(r"^https://github\.com/([^/]+)/([^/]+)/pull/\d+", arg)
        if url:
            return url.group(1), url.group(2)
    return None


def gh_pr_call(seg: list[str], command: str, cwd: str, env: dict) -> Call | None:
    args = seg[3:]
    if seg[2] == "create" and "--web" in args:
        return None
    body_file = flag_value(args, ("--body-file", "-F"))
    has_body = body_file is not None or flag_value(args, ("--body", "-b")) is not None
    if seg[2] == "edit" and not has_body:
        return None
    if gone(body_file, cwd):
        return None
    extra = read_file(body_file, cwd) if body_file and body_file != "-" else ""
    repo = parse_slug(flag_value(args, ("--repo", "-R"))) or pr_url_repo(args)
    repo = repo or parse_slug(env.get("GH_REPO") or os.environ.get("GH_REPO"))
    return Call(command + "\n" + extra, repo)


def has_body_key(path: str, cwd: str) -> bool:
    """False only for a JSON object without "body", such as a title-only update."""
    if path == "-":
        return True
    try:
        data = json.loads(read_file(path, cwd) or "{}")
    except ValueError:
        return True
    return not isinstance(data, dict) or "body" in data


def gh_api_call(seg: list[str], command: str, cwd: str, env: dict) -> Call | None:
    path = next((a for a in seg[2:] if re.match(r"^/?repos/[^/]+/[^/]+/pulls(/\d+)?$", a)), None)
    method = (flag_value(seg, ("-X", "--method")) or "").upper()
    if path is None or method == "GET":
        return None
    fields = [re.sub(r"^--(raw-)?field=", "", a) for a in seg]
    fields = [f for f in fields if f.startswith("body=")]
    input_file = flag_value(seg, ("--input",))
    writes = input_file is not None or any(
        re.match(r"^(-[fF]|--field|--raw-field)(=|$)", a) for a in seg
    )
    # gh sends a POST when fields are given, so a write to the collection creates a PR.
    creates = writes and not re.search(r"/pulls/\d+$", path)
    has_body = fields or (input_file is not None and has_body_key(input_file, cwd))
    if not creates and not has_body:
        return None
    body_files = [f[len("body=@") :] for f in fields if f.startswith("body=@")]
    if any(gone(path, cwd) for path in [*body_files, input_file]):
        return None
    extra = ""
    for field in fields:
        if field.startswith("body=@"):
            extra += read_file(field[len("body=@") :], cwd)
    if input_file and input_file != "-":
        extra += read_file(input_file, cwd)
    slug = parse_slug(path.lstrip("/").split("/pulls")[0])
    if slug and "{" in slug[0]:
        # gh fills {owner} and {repo} from GH_REPO or the git remote, so resolve them the same way.
        slug = parse_slug(env.get("GH_REPO") or os.environ.get("GH_REPO"))
    return Call(command + "\n" + extra, slug)


def expand(token: str, variables: dict) -> str:
    """Expand $NAME and ${NAME} that the command or the environment defines. Leave others."""

    def value(match: re.Match) -> str:
        name = match.group(1) or match.group(2)
        return variables.get(name, os.environ.get(name, match.group(0)))

    return re.sub(r"\$\{(\w+)\}|\$(\w+)", value, token)


def bash_calls(command: str, cwd: str) -> list[Call]:
    calls, directory, variables, exported = [], cwd, {}, {}
    for seg in segments(command):
        env = {}
        exporting = seg[0] == "export"
        if exporting:
            seg = seg[1:]
        while seg and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", seg[0]):
            name, _, value = seg.pop(0).partition("=")
            env[name] = expand(value, variables)
        if not seg:
            variables.update(env)
            if exporting:
                exported.update(env)
            continue
        seg = [expand(tok, {**variables, **env}) for tok in seg]
        if seg[0] == "cd" and len(seg) > 1:
            directory = str(Path(directory) / Path(seg[1]).expanduser())
            continue
        call = None
        if seg[:2] == ["gh", "pr"] and len(seg) > 2 and seg[2] in ("create", "edit"):
            call = gh_pr_call(seg, command, directory, {**exported, **env})
        elif seg[:2] == ["gh", "api"]:
            call = gh_api_call(seg, command, directory, {**exported, **env})
        if call is not None:
            call.repo = call.repo or remote_repo(directory)
            call.cwd = directory
            calls.append(call)
    return calls


def mcp_call(tool: str, tool_input: dict) -> Call | None:
    body = tool_input.get("body")
    if body is None and tool.endswith("update_pull_request"):
        return None
    owner, repo = tool_input.get("owner"), tool_input.get("repo")
    slug = (owner, repo) if owner and repo else parse_slug(tool_input.get("repo"))
    return Call(str(body or ""), slug)


def find_calls(payload: dict) -> list[Call]:
    tool, tool_input = payload.get("tool_name", ""), payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if tool == "Bash":
        return bash_calls(tool_input.get("command", ""), cwd)
    if re.search(r"(create|update)_pull_request$", tool):
        call = mcp_call(tool, tool_input)
        if call:
            call.cwd = cwd
        return [call] if call else []
    return []


def evaluate(payload: dict, fetch: Fetch = fetch_template) -> list[str]:
    """Return the problems with the pull request bodies in the tool call, or an empty list."""
    reasons = []
    for call in find_calls(payload):
        if call.repo is None or call.repo[0].lower() not in OWNERS:
            continue
        owner, repo = call.repo[0].lower(), call.repo[1].lower()
        template = find_template(owner, repo, call.cwd, fetch)
        if template is None:
            continue
        found = problems(call.body, template)
        if found:
            reasons.append(f"{owner}/{repo}: " + "; ".join(found))
    return reasons


def main() -> int:
    payload = json.load(sys.stdin)
    try:
        reasons = evaluate(payload)
    except (TemplateLookupError, OSError, subprocess.SubprocessError, ValueError) as err:
        print(f"PR template check could not run: {err}", file=sys.stderr)
        return 2
    if not reasons:
        return 0
    print(
        "The pull request body does not follow the repository's PR template.\n"
        + "\n".join(reasons)
        + "\nThe call ran. If it created or updated the PR, fix the body now with gh pr edit "
        "<number or URL> --repo <owner>/<repo> --body. Use the repository's "
        "pull_request_template.md, else the default in the org's .github repository, else "
        "the one in 84codes/.github. Keep every heading, and replace the italic guidance and "
        "the HTML comment with your answers.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
