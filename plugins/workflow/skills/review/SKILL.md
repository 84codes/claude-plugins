---
name: review
description: Verify the change, review it with the built-in code-review skill, and fix the findings that have evidence. When the branch has an open pull request, push the fixes and mark the head commit reviewed, so that the pull request can go ready. Use when the workflow hook says to run workflow:review, when the user asks for the workflow review, or when the user types /workflow:review. Args are optional, for example "2" for at most 2 rounds, a base ref such as "origin/main", or "since <commit>" to review only the changes after that commit.
---

# Workflow review

One fresh review finds most real bugs. Later rounds find mostly guards for states that do not occur. Each guard adds code, and the next round then reviews that code. This loop stops as soon as a round finds no new Important bug.

## Inputs

- Max rounds: a number in the args. The default is 3. If the user asks for more than 3, warn once that more rounds add guards, not bugs. Then do what they ask.
- Base: a git ref in the args. Else the base branch of the open pull request for this branch (`gh pr view --json baseRefName`). Else the merge base with `origin/main` (or `origin/master`).
- `since <commit>` in the args: an earlier workflow review covered the change up to this commit, and the pull request is probably ready. Round 1 then reviews only `git diff <commit> -- <files>`, where the files are the ones in `git diff --name-only $(git merge-base <base> HEAD)` after `git add -N .`. That leaves out most of what a merge or a rebase brought in from the base branch. First run `git fetch origin <commit>` and `git fetch origin <branch>:refs/remotes/origin/<branch>` for the base branch. If git finds no merge base, run `git fetch --unshallow`.
- Scope: the diff from the base to the working tree, with uncommitted and untracked files.
- Rules: the code-review skill reads `CLAUDE.md`, and `REVIEW.md` from the default branch.

## Verify

Before the first round, run the tests and the linters for the changed code. Use the commands in the repository's CLAUDE.md, AGENTS.md, Makefile or package.json. Keep the commands and the last lines of the output. They go in the HOW section of the pull request body.

If a test or a linter fails, fix the cause before the review starts.

## Round 1

1. Run `git add -N .` so that untracked files show in the diff. Run `git diff <base>` and `git status --short`. If the diff is empty, stop and tell the user.
2. Start the built-in `code-review` skill with the Skill tool and the args below. It reviews in its own context, so do not send your opinion of the code. It can run in the background. Wait for its findings, and do not edit files before they arrive. If the skill is not available, stop and tell the user. Do not review the change yourself in its place.
3. Triage each finding yourself. The code-review skill reports more than you must fix. Read the code for each one:
   - Important, with evidence: fix it. Evidence is a failing test (write it first when the project has tests) or a path from a real caller to the bad line. A real caller is a route, a job, a CLI command or an existing test.
   - Important, with no evidence: reject it. Write the reason, for example "no caller sends nil". A finding about a prompt or a document has evidence when a reader who follows the text does the wrong thing.
   - Nit: fix it if it is in the changed lines and takes a minute. Otherwise reject it. A Nit never starts a new round.
   - Pre-existing: first check that `git diff <base>` does not show the line. If it does, this pull request added the bug and an earlier round missed it, so triage it as Important or Nit. Otherwise do not fix it. List it for the user.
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

- The review covers only `git diff <snapshot>`, the fixes since the last round. An earlier round reviewed the rest of the change.
- The args hold the ledger, and the review does not report a ledger finding again. It can report a rejected finding again only with new evidence that the rejection reason does not cover.

Also stop when most new findings are about code that an earlier fix added. That pattern shows that the fixes cause the findings. Tell the user which guards to look at.

## Mark the head commit

Do this step only when all of these are true:

- The branch has an open pull request.
- No Important finding is open. Each one is fixed, or rejected with a reason.
- The tests and the linters pass.

Then:

1. Run `git reset -q`. It removes the intent-to-add entries that `git add -N .` made, and keeps the file contents. Stage by path the files in round 1's `git status --short` and the files that the fixes made. Do not stage a stray file that the change did not make. Commit them. Push the branch.
2. Run `python3 <this skill's base directory>/mark_reviewed.py --rounds <N> --fixed <number of fixed Important findings>`. The script adds the head commit to the review marker, a file in the repository's git directory. It also writes the commit in a hidden comment in the pull request body. In a repository that requires the review, a GitHub workflow reads it and sets the commit status `workflow-review`. Run it before the pull request goes ready and before `/ship` starts, because `/ship` blocks other GitHub calls. If the output says `NOT SET`, fix the cause and run the script again. The script refuses when the working tree has uncommitted changes, or when the head commit is not pushed.

A push before `gh pr ready` needs a new review, because the marker lists the old head commit. After the pull request is ready, small fixes do not. When more than 25 lines changed since the reviewed commit, a hook asks for a new review with `since <commit>`. In a repository that requires the review, the GitHub workflow copies the status to the new head commit.

If an Important finding stays open, do not mark the commit. If the pull request is ready, turn it back into a draft. Tell the user the finding.

## Review args

Fill in the placeholders. Leave out the line marked "Round 2+" in round 1. Keep the level `high`, because without a level the skill uses the one that the user typed last. Keep the 2 flags, because the skill hides a broken `CLAUDE.md` rule without them.

```
high --include-nits --include-pre-existing the changes in <repo path> that `git diff <base, commit or snapshot>` shows (with `-- <files>` after `since`), with uncommitted files. Do not read the pull request or its comments on GitHub.
Goal of the change: <goal in 1-2 sentences>.
If the repository has an AGENTS.md, its rules count too.
Round 2+: These findings were reported and decided before: <ledger>. Do not report them again. Report a rejected finding again only with new evidence.
Also check:
1. Each point where the code can stop or fail between two steps. What state stays behind? Does a rerun, a retry or the documented undo repair it?
2. Each branch of a rule in code, in a prompt or in a document, the "otherwise" branch too. Is it right for every case that reaches it?
3. State that existed before the code runs, or that changes while it runs.
4. Each fact about an outside service (a price, a limit, how an API behaves). Compare it with the documentation of that service.
5. Each claim in the documents and the tests. Does the code do it on every path? Does the test fail without the change?
6. Code, options or abstractions that the goal does not need.
```

## Output

After the last round, give a short result:

- The number of rounds that ran, and why the loop stopped.
- The ledger, 1 line per finding. It is for the user only. Do not put it in a pull request description.
- The Pre-existing findings, 1 line each.
- The test and linter status, and whether the head commit is marked.
