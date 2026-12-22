# pr-template

A Claude Code hook that checks the body of a pull request in an 84codes enterprise repository. When the body does not follow the PR template, the hook tells Claude to fix it.

## What it checks

The hook runs after these tool calls:

- `gh pr create` and `gh pr edit` with a body (`--body`, `--body-file`, or no body flag on create)
- `gh api` calls that write `body` to `repos/<owner>/<repo>/pulls` or `pulls/<number>`
- MCP tools whose name ends in `create_pull_request` or `update_pull_request`

The hook checks repositories owned by the active orgs in the 84codes GitHub enterprise: `84codes`, `84ops`, `cloudamqp` and `lavinmq`. To add an org, add it to `OWNERS` in `hooks/check_pr_body.py`. It uses the first template it finds in this order:

1. The repository's own `pull_request_template.md` in `.github/`, the root, or `docs/`.
2. The default in the org's own `.github` repository.
3. The default in `84codes/.github`. GitHub does not apply this one to other orgs, but the hook does, so all orgs use one template.

The hook reads the repository's template from the local checkout when the session runs in one, else from the default branch with `gh api`. It reads the org defaults from `raw.githubusercontent.com` without credentials, and uses `gh api` only when that host is not reachable. The hook reports a problem when one of these is true:

- The body does not contain a heading from the template.
- The body still contains italic guidance text from the template.
- The body still contains the template's HTML comment.

Claude reads the message and fixes the body with `gh pr edit`. That edit runs the check again. The hook ignores other owners, `gh pr create --web`, and repositories with no template. It also skips a call when the body file is gone, for example when the same command deletes it.

If the template lookup fails for a reason other than "not found", the hook shows the `gh` error to Claude.

The check runs after the call, so a body that does not follow the template is on GitHub until Claude fixes it. The org settings enable the plugin for every session, so the check does not need to stop the call. A PreToolUse hook on shell commands also stops `/steward` from starting.

## PR description rules

At every session start (startup, resume, `/clear`, compaction, fork), a SessionStart hook adds the rules in [`pr-descriptions.md`](pr-descriptions.md) to the context. The rules tell Claude to fit the description to the size of the diff and to not retell the code. After each push to a branch with an open PR, the rules tell Claude to check that the description still matches the change. When Claude updates a description, the rules tell it to describe the change as it is now, without commit numbers or review history. The template check above makes sure every section is there. These rules are about what goes in each section. To change the rules, edit `pr-descriptions.md`.

The hook also adds a line with the time, the start source and the session ID to `session-start.log` in the plugin data directory (`CLAUDE_PLUGIN_DATA`). If a session has no rules and no line in the log, the hook did not run.

## Requirements

- `python3` 3.9 or later (standard library only)
- `gh`, signed in

## Install

```
/plugin marketplace add 84codes/claude-plugins
/plugin install pr-template@84codes
```

## Develop

```
python3 -m unittest discover -s plugins/pr-template/tests
uvx ruff check plugins/pr-template && uvx ruff format --check plugins/pr-template
claude --plugin-dir plugins/pr-template
```

`tests/fixtures/org_template.md` is a copy of the org template in `84codes/.github`. The tests use it as sample data. The hook always reads the live template.
