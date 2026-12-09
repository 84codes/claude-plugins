# pr-template

A Claude Code hook that blocks a pull request in an 84codes repository when its body does not follow the PR template.

## What it checks

The hook runs before these tool calls:

- `gh pr create` and `gh pr edit` with a body (`--body`, `--body-file`, or no body flag on create)
- `gh api` calls that write `body` to `repos/<owner>/<repo>/pulls` or `pulls/<number>`
- MCP tools whose name ends in `create_pull_request` or `update_pull_request`

For a repository owned by `84codes`, the hook uses the same order as GitHub: the repository's own `pull_request_template.md` in `.github/`, the root, or `docs/`, then the org default in `84codes/.github`. It reads the repository's template from the local checkout when the session runs in one, else from the default branch with `gh api`. It reads the org default from `raw.githubusercontent.com` without credentials, and uses `gh api` only when that host is not reachable. The hook blocks the call when one of these is true:

- The body does not contain a heading from the template.
- The body still contains italic guidance text from the template.
- The body still contains the template's HTML comment.

Claude reads the block message, rewrites the body, and tries again. The hook ignores other owners, `gh pr create --web`, and repositories with no template.

If the template lookup fails for a reason other than "not found", the hook blocks the call and shows the `gh` error.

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
