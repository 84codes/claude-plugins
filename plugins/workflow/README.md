# workflow

The 84codes pull request workflow for Claude Code. It gives each session the same steps before a pull request goes ready. Claude runs the tests and the linters, and the built-in `/code-review` reviews the change in its own context. Claude fixes the findings that have evidence. A check tells Claude to run that review when a pull request goes ready without it. After a pull request goes ready, the plugin tells Claude to handle 1 Copilot review. Large fixes after that get a new local review, not a new Copilot review.

The plugin acts only in repositories of the orgs in the 84codes GitHub enterprise: `84codes`, `84ops`, `cloudamqp` and `lavinmq`. In other repositories it does nothing. To add an org, add it to `OWNERS` in [common.py](hooks/common.py).

## What it does

| Piece | When | What it does |
| --- | --- | --- |
| [session_rules.py](hooks/session_rules.py) | Session start, resume, `/clear`, compaction | Adds [the org rules](rules/org.md) to the context. Adds the rules for each language that the repository uses: Ruby (`Gemfile`), Crystal (`shard.yml`), Node (`package.json`). |
| [ready_check.py](hooks/ready_check.py) | After a Bash call | After a pull request goes ready (`gh pr ready`, or `gh pr create` without `--draft`, or the same with `gh api`), tells Claude to wait for the first Copilot review and handle its findings. It tells Claude not to wait or ask for another one. When the review marker does not list the head commit, it also tells Claude to run the `workflow:review` skill now. |
| [pr_flow.py](hooks/pr_flow.py) | After a Bash call | After `gh pr create --draft` or `gh api` opens a draft pull request, tells Claude to run the `workflow:review` skill and then mark the pull request ready. |
| [push_check.py](hooks/push_check.py) | After a Bash call | After a push to a ready pull request, counts the lines that changed since the reviewed commit. Above 25 lines, tells Claude to run the `workflow:review` skill on those changes. A rebase, a merge of the base branch or a rename does not count. It also runs when the Bash call fails, because the push can succeed before a later command fails. |
| [review skill](skills/review/SKILL.md) | `/workflow:review`, or when `pr_flow.py` starts it | Runs the tests and the linters. Starts the built-in `/code-review` at level `high`, with a list of extra checks. Fixes only Important findings with evidence, for at most 3 rounds. Then pushes and adds the head commit to the review marker with [mark_reviewed.py](skills/review/mark_reviewed.py). |

The PR template check is in the separate [pr-template](../pr-template) plugin. Enable both.

## Steps for a pull request

1. Claude opens the pull request as a draft. For a pull request that is not a draft, the check tells Claude to run the review.
2. The `pr_flow.py` hook tells Claude to run `workflow:review`.
3. The review fixes what it can, pushes, and adds the head commit to the review marker.
4. Claude runs `gh pr ready`, and the pull request goes ready. The check reads the marker.
5. Copilot reviews the pull request on GitHub once. Claude waits for that review, fixes the findings that have evidence, and replies to the others with the reason. When more than 25 lines changed since the reviewed commit, the `push_check.py` hook asks for a new workflow review of those changes.
6. Claude Approvals decides if a human must approve.

A push after the review and before the pull request goes ready moves the head commit, so the check asks for a new review. The checks see only Claude Code sessions.

The review marker is the file `claude-review` in the repository's git directory, for example `.git/claude-review`. All git worktrees of the repository share it. It is local, so the checks can read it without a GitHub call.

`mark_reviewed.py` also writes the reviewed commit in a hidden comment in the pull request body, for example `<!-- workflow-review: <commit> 1 round(s), 0 Important finding(s) fixed -->`. Run the review before `/ship`, because `/ship` blocks other GitHub calls while it watches a pull request.

## Require the review before a merge

The hooks only see shell commands in a Claude Code session, so a script that opens a pull request can pass them. To be sure, let GitHub block the merge:

1. Add a workflow to the repository that sets the commit status `workflow-review`. [84codes/84bot](https://github.com/84codes/84bot/blob/main/.github/workflows/workflow-review.yml) is the first repository to try it. The workflow sets the status when the pull request body names the head commit. Claude does not set the status itself, because cloud sessions refuse that call. The workflow also accepts a pull request that has no commits from Claude, copies the status to commits that are pushed after the pull request is ready (however large they are), and turns an unreviewed pull request back into a draft.
2. Make `workflow-review` a required status check for the default branch, with GitHub Actions as the source.

The check stops a forgotten review. It does not stop a person or a session that writes the comment on purpose.

All checks run after the call and never block it. `/steward` does not start when a plugin has a PreToolUse hook on shell commands. The org settings enable the plugin for every session, so a warning is enough.

## Repository rules

Each repository can add a `REVIEW.md` at its root. `/code-review` reads it from the default branch, together with `CLAUDE.md` and `AGENTS.md`. Write in it what a bug looks like in that code, which paths to skip, and which findings to drop.

## Install for the organization

An admin sets these keys in the server-managed settings on claude.ai. The settings reach the CLI, the desktop app and Claude Code on the web. Claude Code installs the plugins at the start of the next session.

```json
{
  "extraKnownMarketplaces": {
    "84codes": {
      "source": { "source": "github", "repo": "84codes/claude-plugins" }
    }
  },
  "enabledPlugins": {
    "pr-template@84codes": true,
    "workflow@84codes": true
  }
}
```

## Install for yourself

```
/plugin marketplace add 84codes/claude-plugins
/plugin install workflow@84codes
```

## Requirements

- Claude Code 2.1.339 or later, so that `/code-review` reads `REVIEW.md` and can report nits
- `python3` 3.9 or later (standard library only)
- `git`
- `gh`, signed in

## Tests

```
python3 -m unittest discover -s tests
ruff check . && ruff format --check .
```
