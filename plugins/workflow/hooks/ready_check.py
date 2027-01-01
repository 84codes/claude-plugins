#!/usr/bin/env python3
"""PostToolUse hook: in an 84codes repo, tell Claude what to do after a PR goes ready.

A PR goes ready with `gh pr ready`, or with `gh pr create` without --draft. Cloud sessions use
`gh api` for both. When the review
marker (see common.marker_path) does not list the PR's head commit, the hook tells Claude to
run the workflow review now. In both cases it tells Claude to handle the Copilot review.
The hook runs after the call because /steward does not start when a plugin has a PreToolUse
hook on shell commands. It never blocks: the text reaches Claude as additionalContext.
"""

from __future__ import annotations

import json
import sys

import common

DRAFT_FLAGS = ("-d", "--draft")
VALUE_FLAGS = ("-R", "--repo")
# gh pr view fails with these texts when the PR does not exist, so `gh pr ready` failed too.
NO_PR = ("Could not resolve to a PullRequest", "no pull requests found")

COPILOT_STEPS = """Copilot reviews {url} once. Handle that review before you say that the PR is \
done:
1. Read the reviews with `gh api --paginate repos/{slug}/pulls/{number}/reviews`. If Copilot has \
reviewed any commit of this PR, go to step 2. Else wait for its review, for example with \
`gh event listen --resource {url} --event com.github.pull_request.review.submitted.v1 \
--timeout 30m`. That command misses a review that arrives before it starts, so run it in the \
background and then read the reviews again. The event also fires for other reviews, so check that \
the new review is from Copilot. A review that only says that Copilot hit an error does not \
count. If no Copilot review comes in 30 minutes, tell the user and stop.
2. Read the line comments with `gh api --paginate repos/{slug}/pulls/{number}/comments`. The \
comments from Copilot hold the findings. Leave the threads that a person started, and skip the \
ones that you already answered. Fix a finding when you can show the bug: a failing test, or a \
path from a real caller to the bad line. Else decline it.
3. Push the fixes together, in 1 push. Reply to each Copilot thread with the fix or with the \
reason that you declined it. Then resolve it.
4. Do not wait for another Copilot review after the push, and do not ask for one. Each one costs \
money. If Copilot reviews the push anyway and its findings are there before you finish, handle \
them the same way.
A small fix in this step does not need a new workflow review. After a large one, a hook asks for \
it. If a /steward or /ship watch handles this PR and includes Copilot, leave the review to the \
watch."""

OPENED_READY = "{url} opened ready, not as a draft, so the workflow review did not run."
UNMARKED = "{url} went ready, but the workflow review did not mark its head commit {sha}."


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


def pr_info(repo: common.Repo, selector: str | None, directory: str) -> tuple[str, str, str, bool]:
    """Return (head commit, number, URL, is draft) of the PR."""
    # gh refuses --repo without a PR argument, so a bare `gh pr ready` uses the checkout's branch.
    view = ["gh", "pr", "view", *([selector, "-R", "/".join(repo)] if selector else [])]
    jq = '"\\(.headRefOid) \\(.number) \\(.url) \\(.isDraft)"'
    sha, number, url, draft = common.run(
        [*view, "--json", "headRefOid,number,url,isDraft", "--jq", jq], directory
    ).split()
    return sha, number, url, draft == "true"


def check(seg: list[str], directory: str, output: str) -> str | None:
    """Return the text for Claude after one simple command, or None."""
    api_created = common.api_created_pr(seg, output, directory)
    api_ready = common.api_ready_pr(seg, directory)
    if api_created or api_ready:
        return check_api(api_created, api_ready, directory)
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
        created = common.pr_url(output)
        if created is None:
            return None
        number = created[1]
        url = f"https://github.com/{slug}/pull/{number}"
        review = OPENED_READY.format(url=url)
    else:
        try:
            sha, number, url, draft = pr_info(repo, pr_selector(seg), directory)
        except common.GhError as err:
            if any(text in str(err) for text in NO_PR):
                return None
            raise
        if draft:
            # The command did not make the PR ready, for example because gh failed.
            return None
        review = None
        if sha not in common.reviewed(directory):
            review = UNMARKED.format(url=url, sha=sha[:7])
    return steps_text(repo, number, url, review, f"`gh pr ready {url} --undo`")


def check_api(
    created: tuple[common.Repo | None, str] | None,
    ready: tuple[common.Repo | None, str] | None,
    directory: str,
) -> str | None:
    """The same check for a PR that `gh api` opened or marked ready."""
    repo, number = created or ready
    if not common.in_scope(repo):
        return None
    sha, draft = common.api_pr_info(repo, number, directory)
    if draft:
        return None
    slug = "/".join(repo)
    url = f"https://github.com/{slug}/pull/{number}"
    review = None
    if created:
        review = OPENED_READY.format(url=url)
    elif sha not in common.reviewed(directory):
        review = UNMARKED.format(url=url, sha=sha[:7])
    undo = (
        f"`gh pr ready {url} --undo` (in a cloud session, "
        f"`gh api -X POST repos/{slug}/pulls/{number}/ccr/convert_to_draft`)"
    )
    return steps_text(repo, number, url, review, undo)


def steps_text(repo: common.Repo, number: str, url: str, review: str | None, undo: str) -> str:
    steps = COPILOT_STEPS.format(url=url, slug="/".join(repo), number=number)
    if review is None:
        return steps
    redo = (
        f"`gh pr ready {url}` (in a cloud session, "
        f"`gh api -X POST repos/{'/'.join(repo)}/pulls/{number}/ccr/ready_for_review`)"
    )
    return (
        f"{review} Run the workflow:review skill on the PR's branch now. If it ends with an "
        f"Important finding that you cannot fix, run {undo} and tell the user. "
        "A GitHub workflow in the repository can turn the PR back into a draft meanwhile. When the "
        f"review has marked the head commit, check that, and mark it ready again: {redo}. "
        "Next time, open the PR as a draft and run the review before it goes ready.\n" + steps
    )


def evaluate(payload: dict) -> list[str]:
    if payload.get("tool_name") != "Bash":
        return []
    command = (payload.get("tool_input") or {}).get("command", "")
    cwd = payload.get("cwd") or "."
    response = payload.get("tool_response") or {}
    output = response.get("stdout", "") if isinstance(response, dict) else str(response)
    texts = []
    for seg, directory in common.segments(command, cwd):
        text = check(seg, directory, output)
        if text:
            texts.append(text)
    return texts


def main() -> int:
    payload = json.load(sys.stdin)
    try:
        texts = evaluate(payload)
    except (common.GhError, OSError) as err:
        texts = [
            f"The workflow ready check could not look up the PR or read the review marker: {err}"
        ]
    if texts:
        context = "\n".join(texts)
        output = {
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}
        }
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
