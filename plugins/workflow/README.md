# workflow

The 84codes pull request workflow for Claude Code. It gives each session the same steps before a pull request goes ready. Claude runs the tests and the linters, and 1 clean-context agent reviews the change. Claude fixes the findings that have evidence. A gate blocks ready without that review.

The plugin acts only in the repositories in [repos.txt](repos.txt). In other repositories it does nothing. To add a repository, add a line to that file in a pull request.

## What it does

| Piece | When | What it does |
| --- | --- | --- |
| [session_rules.py](hooks/session_rules.py) | Session start, resume, `/clear`, compaction | Adds [the org rules](rules/org.md) to the context. Adds the rules for each language that the repository uses: Ruby (`Gemfile`), Crystal (`shard.yml`), Node (`package.json`). |
| [ready_gate.py](hooks/ready_gate.py) | Before a Bash call | Blocks `gh pr create` without `--draft`. Blocks `gh pr ready` until the head commit of the pull request has a successful `claude-review/local` status. |
| [pr_flow.py](hooks/pr_flow.py) | After a Bash call | After `gh pr create --draft` opens a pull request, tells Claude to run the `workflow:review` skill and then mark the pull request ready. |
| [review skill](skills/review/SKILL.md) | `/workflow:review`, or when `pr_flow.py` starts it | Runs the tests and the linters. Starts 1 fresh agent that reviews the diff against `REVIEW.md` and `CLAUDE.md`. Fixes only Important findings with evidence, for at most 3 rounds. Then pushes and marks the head commit with [mark_reviewed.py](skills/review/mark_reviewed.py). |

The PR template check is in the separate [pr-template](../pr-template) plugin. Enable both.

## Steps for a pull request

1. Claude opens the pull request as a draft. The gate refuses a pull request that is not a draft.
2. The `pr_flow.py` hook tells Claude to run `workflow:review`.
3. The review fixes what it can, pushes, and sets `claude-review/local` on the head commit.
4. Claude runs `gh pr ready`. The gate checks the status, and the pull request goes ready.
5. Copilot reviews the pull request on GitHub, and Claude Approvals decides if a human must approve.

A push after the review moves the head commit, so the gate needs a new review. To mark a pull request ready without the review, use the GitHub web page. The gate checks only Claude Code sessions.

## Repository rules

Each repository can add a `REVIEW.md` at its root. The reviewer reads it together with `CLAUDE.md` and `AGENTS.md`. Write in it what a bug looks like in that code, which paths to skip, and which findings to drop.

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

- `python3` 3.9 or later (standard library only)
- `git`
- `gh`, signed in, with write access to the repository (to set the commit status)

## Tests

```
python3 -m unittest discover -s tests
ruff check . && ruff format --check .
```
