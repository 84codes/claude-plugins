---
name: review
description: Verify the change, review it with a clean-context agent, and fix the findings that have evidence. When the branch has an open pull request, push the fixes and mark the head commit reviewed, so that the pull request can go ready. Use when the workflow hook says to run workflow:review, when the user asks for the workflow review, or when the user types /workflow:review. Args are optional, for example "2" for at most 2 rounds, or a base ref such as "origin/main".
---

# Workflow review

One fresh review finds most real bugs. Later rounds find mostly guards for states that do not occur. Each guard adds code, and the next round then reviews that code. This loop stops as soon as a round finds no new Important bug.

## Inputs

- Max rounds: a number in the args. The default is 3. If the user asks for more than 3, warn once that more rounds add guards, not bugs. Then do what they ask.
- Base: a git ref in the args. Else the base branch of the open pull request for this branch (`gh pr view --json baseRefName`). Else the merge base with `origin/main` (or `origin/master`).
- Scope: the diff from the base to the working tree, with uncommitted and untracked files.
- Rules: `REVIEW.md` at the repository root, and `CLAUDE.md` or `AGENTS.md`. Without a `REVIEW.md`, the reviewer prompt below holds the default rules.

## Verify

Before the first round, run the tests and the linters for the changed code. Use the commands in the repository's CLAUDE.md, AGENTS.md, Makefile or package.json. Keep the commands and the last lines of the output. They go in the HOW section of the pull request body.

If a test or a linter fails, fix the cause before the review starts.

## Round 1

1. Run `git add -N .` so that untracked files show in the diff. Run `git diff <base>` and `git status --short`. If the diff is empty, stop and tell the user.
2. Start one fresh agent with the Agent tool (`subagent_type: general-purpose`). Send it the reviewer prompt below. Do not send your opinion of the code.
3. Triage each finding yourself. Read the code for each one:
   - Important, with evidence: fix it. Evidence is a failing test (write it first when the project has tests) or a path from a real caller to the bad line. A real caller is a route, a job, a CLI command or an existing test.
   - Important, with no evidence: reject it. Write the reason, for example "no caller sends nil".
   - Nit: fix it if it is in the changed lines and takes a minute. Otherwise reject it. A Nit never starts a new round.
   - Pre-existing: do not fix it. List it for the user.
   - Out of scope, or a matter of taste: reject it and write the reason.
4. Run the tests and the linters again. If a test fails, fix the cause.
5. Add each finding to the ledger: round, tag, `file:line`, the finding in 1 line, and the decision (fixed, or rejected with the reason).
6. Save a snapshot of the working tree: run `git add -N .`, then `git stash create`. It prints a commit id and does not change the working tree. If it prints nothing, use `HEAD`.

## Next round

Start a next round only when all of these are true:

- The last round fixed at least 1 Important finding.
- That fix changed behavior. A test, a comment or a rename does not count.
- The round count is below the max.

Otherwise, stop.

A next round has the same steps as round 1, with these changes:

- The reviewer reviews only `git diff <snapshot>`, the fixes since the last round. An earlier round reviewed the rest of the change.
- The reviewer gets the ledger and does not report a ledger finding again. It can report a rejected finding again only with new evidence that the rejection reason does not cover.

Also stop when most new findings are about code that an earlier fix added. That pattern shows that the fixes cause the findings. Tell the user which guards to look at.

## Mark the head commit

Do this step only when all of these are true:

- The branch has an open pull request.
- No Important finding is open. Each one is fixed, or rejected with a reason.
- The tests and the linters pass.

Then:

1. Run `git reset -q`. It removes the intent-to-add entries that `git add -N .` made, and keeps the file contents. Stage by path the files in round 1's `git status --short` and the files that the fixes made. Do not stage a stray file that the change did not make. Commit them. Push the branch.
2. Run `python3 <this skill's base directory>/mark_reviewed.py --rounds <N> --fixed <number of fixed Important findings>`. The script adds the head commit to the review marker, a file in the repository's git directory. It also writes the commit in a hidden comment in the pull request body. In a repository that requires the review, a GitHub workflow reads it and sets the commit status `workflow-review`. Run it before the pull request goes ready and before `/ship` starts, because `/ship` blocks other GitHub calls. If the output says `NOT SET`, fix the cause and run the script again. The script refuses when the working tree has uncommitted changes, or when the head commit is not pushed.

A push before `gh pr ready` needs a new review, because the marker lists the old head commit. A push after the pull request is ready does not. In a repository that requires the review, the GitHub workflow copies the status to the new head commit.

If an Important finding stays open, do not mark the commit. Tell the user the finding.

## Reviewer prompt

Send this text. Fill in the placeholders. Leave out the lines marked "Round 2+" in round 1.

```
Review the change in <repo path> from <base ref> to the working tree. Run `git diff <base ref>` and read the full files around each change.
Round 2+: Review only the lines in `git diff <snapshot>`. Those are fixes for earlier findings. An earlier round reviewed the rest of the change.
Goal of the change: <goal in 1-2 sentences>.
Read REVIEW.md, CLAUDE.md and AGENTS.md in the repository if they exist. Their rules count as findings.
Do not edit files.

Look for: wrong results, crashes, data loss, security holes (injection, missing authorization, secrets or user data in logs or URLs), concurrency bugs, and errors that the code catches and then ignores.

Tag each finding:
- Important: a bug that a real input or state triggers. Name the input. Name the path from a real caller (a route, a job, a CLI command, a test) to the bad line. If you cannot name both, drop the finding.
- Nit: a small fix in the changed lines. Report at most 3.
- Pre-existing: a bug in lines that the change did not touch. Report it only if the change makes it reachable or worse.

These are not findings:
- A null check, fallback, retry or try/catch for a state that the code cannot reach.
- A caller, an input or a configuration that does not exist in this repository.
- Style that the linters do not flag.
- A refactor, a rename or a new abstraction.
- Debt outside the change.

Scope creep is a finding: code, options or abstractions that the goal does not need.

Round 2+: These findings were reported and decided before: <ledger>. Do not report them again. Report a rejected finding again only with new evidence.

Start with the count, for example "1 Important, 2 Nits". If you find nothing real, write "Nothing to fix" and stop. A list with 0 findings is a normal result.
For each finding, give: the tag, the file and line, what goes wrong, the input that causes it, and a fix in 1-2 lines.
```

## Output

After the last round, give a short result:

- The number of rounds that ran, and why the loop stopped.
- The ledger, 1 line per finding. It is for the user only. Do not put it in a pull request description.
- The Pre-existing findings, 1 line each.
- The test and linter status, and whether the head commit is marked.
