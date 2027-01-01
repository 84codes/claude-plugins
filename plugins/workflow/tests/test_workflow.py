import io
import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "skills" / "review"))

import common  # noqa: E402
import mark_reviewed  # noqa: E402
import pr_flow  # noqa: E402
import push_check  # noqa: E402
import ready_check  # noqa: E402
import session_rules  # noqa: E402

ORG_REPO = "git@github.com:84codes/machines.git"
OUTSIDE = "https://github.com/someone/other.git"
REAL_RUN = common.run
API_CREATE = "gh api repos/84codes/machines/pulls -f title=t -f head=b -f base=main"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def make_repo(remote, files=()):
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name)
    git(path, "init", "-q", "-b", "main")
    git(path, "remote", "add", "origin", remote)
    for name in files:
        (path / name).write_text("")
    return tmp, path


def bash(command, cwd, stdout=""):
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": stdout},
        "cwd": str(cwd),
    }


class FakeGh:
    """Answers gh calls; passes other commands to the real runner."""

    def __init__(self, sha="abc1234def", error=None, draft=False, pull=""):
        self.sha, self.error, self.draft, self.pull, self.calls = sha, error, draft, pull, []

    def __call__(self, cmd, cwd=".", timeout=20):
        if cmd[0] != "gh":
            return REAL_RUN(cmd, cwd, timeout)
        self.calls.append(cmd)
        if self.error:
            raise common.GhError(self.error)
        if cmd[1] == "api":
            if "/compare/" in cmd[2]:
                base, sha = cmd[2].split("/compare/")[1].split("...")
                diff = REAL_RUN(["git", "diff", f"origin/{base}...{sha}"], cwd).split("\n")
                patch = "\n".join(line for line in diff if line[:3] not in ("+++", "---"))
                large = {"filename": "large.lock", "changes": 4000}
                return json.dumps({"files": [{"filename": "a", "patch": patch}, large]})
            if cmd[2:4] in (["-X", "GET"], ["-X", "PATCH"]):
                return self.pull
            return f"{self.sha} {'true' if self.draft else 'false'}"
        args = cmd[3 : cmd.index("--json")]
        positional = [a for i, a in enumerate(args) if a != "-R" and args[i - 1] != "-R"]
        if "-R" in args and not positional:
            raise common.GhError("argument required when using the --repo flag")
        draft = "true" if self.draft else "false"
        return f"{self.sha} 5 https://github.com/84codes/machines/pull/5 {draft}"


class RepoTest(unittest.TestCase):
    def repo(self, remote=ORG_REPO, files=()):
        tmp, path = make_repo(remote, files)
        self.addCleanup(tmp.cleanup)
        return path

    def fake_gh(self, **kwargs):
        fake = FakeGh(**kwargs)
        patcher = unittest.mock.patch.object(common, "run", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class TestCommon(unittest.TestCase):
    def test_segments_track_cd_and_drop_env_prefix(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sub = f"{tmp.name}/sub"
        Path(sub).mkdir()
        want = [(["gh", "pr", "ready"], sub), (["ls"], sub)]
        # After the call, the directory in the payload is the one that `cd` went to.
        for cwd in (tmp.name, sub):
            self.assertEqual(common.segments("cd sub && FOO=1 gh pr ready; ls", cwd), want)

    def test_segments_with_an_apostrophe_in_a_heredoc(self):
        command = "cd /; git commit -F - <<'E'\nDon't wait\nE\ngit push; ls"
        segs = common.segments(command, "/base")
        self.assertIn((["git", "push"], "/"), segs)

    def test_in_scope_covers_the_enterprise_orgs_only(self):
        self.assertTrue(common.in_scope(("cloudamqp", "anything")))
        self.assertFalse(common.in_scope(("someone", "machines")))
        self.assertFalse(common.in_scope(None))

    def test_remote_with_ssh_host_alias(self):
        tmp, path = make_repo("git@github-work:84codes/Machines.git")
        self.addCleanup(tmp.cleanup)
        self.assertEqual(common.remote_repo(str(path)), ("84codes", "machines"))

    def test_pr_url(self):
        found = common.pr_url("Created https://github.com/84codes/machines/pull/12\n")
        self.assertEqual(found, (("84codes", "machines"), "12"))
        self.assertIsNone(common.pr_url("no url here"))


class TestReadyCheck(RepoTest):
    URL = "https://github.com/84codes/machines/pull/7\n"

    def marked_repo(self, sha="abc1234def"):
        path = self.repo()
        common.mark(str(path), sha, "test")
        return path

    def test_repo_outside_the_orgs_is_not_checked(self):
        fake = self.fake_gh()
        payload = bash("gh pr ready", self.repo(OUTSIDE))
        self.assertEqual(ready_check.evaluate(payload), [])
        self.assertEqual(fake.calls, [])

    def test_create_without_draft_asks_for_review_and_copilot(self):
        texts = ready_check.evaluate(bash("gh pr create --fill", self.repo(), self.URL))
        self.assertIn("open the PR as a draft", texts[0])
        self.assertIn("workflow:review", texts[0])
        self.assertIn("gh pr ready https://github.com/84codes/machines/pull/7 --undo", texts[0])
        self.assertIn("gh api --paginate repos/84codes/machines/pulls/7/comments", texts[0])
        self.assertNotIn("<", texts[0])

    def test_copilot_reviews_a_pr_once(self):
        [text] = ready_check.evaluate(bash("gh pr create --fill", self.repo(), self.URL))
        self.assertIn("If Copilot has reviewed any commit of this PR, go to step 2", text)
        self.assertIn("Do not wait for another Copilot review", text)
        self.assertNotIn("add-reviewer", text)

    def test_failed_or_draft_create_says_nothing(self):
        cwd = self.repo()
        self.assertEqual(ready_check.evaluate(bash("gh pr create", cwd, "error: no commits")), [])
        for flag in ("--draft", "-d"):
            payload = bash(f"gh pr create {flag}", cwd, self.URL)
            self.assertEqual(ready_check.evaluate(payload), [])

    def test_ready_on_marked_head_asks_only_for_copilot(self):
        fake = self.fake_gh()
        texts = ready_check.evaluate(bash("gh pr ready 5", self.marked_repo()))
        self.assertIn("Copilot", texts[0])
        self.assertNotIn("workflow:review", texts[0])
        self.assertIn("5", fake.calls[0])

    def test_ready_on_unmarked_head_asks_for_review(self):
        self.fake_gh()
        texts = ready_check.evaluate(bash("gh pr ready 5", self.marked_repo("other")))
        self.assertIn("abc1234", texts[0])
        self.assertIn("workflow:review", texts[0])
        self.assertIn("gh pr ready https://github.com/84codes/machines/pull/5 --undo", texts[0])
        self.assertIn("gh api --paginate repos/84codes/machines/pulls/5/reviews", texts[0])

    def test_bare_ready_uses_the_branch(self):
        self.fake_gh()
        texts = ready_check.evaluate(bash("gh pr ready", self.repo()))
        self.assertIn("pulls/5/comments", texts[0])

    def test_draft_false_is_not_a_draft(self):
        texts = ready_check.evaluate(bash("gh pr create --draft=false", self.repo(), self.URL))
        self.assertEqual(len(texts), 1)

    def test_undo_false_is_checked(self):
        self.fake_gh()
        self.assertEqual(
            len(ready_check.evaluate(bash("gh pr ready --undo=false", self.repo()))), 1
        )

    def test_ready_that_left_a_draft_says_nothing(self):
        self.fake_gh(draft=True)
        self.assertEqual(ready_check.evaluate(bash("gh pr ready 5 || true", self.repo())), [])

    def test_ready_on_a_missing_pr_says_nothing(self):
        for error in (
            "GraphQL: Could not resolve to a PullRequest with the number of 99999.",
            'no pull requests found for branch "feature"',
        ):
            self.fake_gh(error=error)
            payload = bash("gh pr ready 99999 || true", self.repo())
            self.assertEqual(ready_check.evaluate(payload), [], error)

    def test_ready_undo_says_nothing(self):
        fake = self.fake_gh()
        self.assertEqual(ready_check.evaluate(bash("gh pr ready --undo", self.repo())), [])
        self.assertEqual(fake.calls, [])

    def test_repo_flag_and_url_select_the_repo(self):
        self.fake_gh()
        cwd = self.repo(OUTSIDE)
        for cmd in (
            "gh pr ready 5 -R 84codes/machines",
            "gh pr ready https://github.com/84codes/machines/pull/5",
        ):
            self.assertEqual(len(ready_check.evaluate(bash(cmd, cwd))), 1, cmd)
        self.assertEqual(ready_check.evaluate(bash("gh pr ready 5 -R someone/other", cwd)), [])

    def test_ready_by_url_outside_a_checkout_asks_for_review(self):
        self.fake_gh()
        with tempfile.TemporaryDirectory() as tmp:
            payload = bash("gh pr ready https://github.com/84codes/machines/pull/5", tmp)
            texts = ready_check.evaluate(payload)
        self.assertIn("workflow:review", texts[0])
        self.assertIn("Copilot", texts[0])

    def test_ready_after_cd_into_org_repo_is_checked(self):
        self.fake_gh()
        path = self.repo()
        texts = ready_check.evaluate(bash(f"cd {path} && gh pr ready", "/"))
        self.assertIn("workflow:review", texts[0])

    def test_api_create_without_draft_asks_for_review(self):
        self.fake_gh()
        texts = ready_check.evaluate(bash(API_CREATE, self.repo(), self.URL))
        self.assertIn("opened ready", texts[0])
        self.assertIn("repos/84codes/machines/pulls/7/ccr/convert_to_draft", texts[0])

    def test_api_draft_create_and_api_reads_say_nothing(self):
        self.fake_gh(draft=True)
        cwd = self.repo()
        self.assertEqual(ready_check.evaluate(bash(API_CREATE, cwd, self.URL)), [])
        for command in (
            "gh api repos/84codes/machines/pulls",
            "gh api -X GET repos/84codes/machines/pulls -f state=open",
            "gh api repos/84codes/machines/pulls/7/comments -f body=hi",
        ):
            fake = self.fake_gh()
            self.assertEqual(ready_check.evaluate(bash(command, cwd, self.URL)), [], command)
            self.assertEqual(fake.calls, [], command)

    def test_api_ready_checks_the_marker(self):
        self.fake_gh()
        command = "gh api -X POST repos/84codes/machines/pulls/5/ccr/ready_for_review"
        marked = ready_check.evaluate(bash(command, self.marked_repo()))
        self.assertNotIn("workflow:review", marked[0])
        self.assertIn("Copilot", marked[0])
        unmarked = ready_check.evaluate(bash(command, self.repo()))
        self.assertIn("abc1234", unmarked[0])
        self.assertIn("workflow:review", unmarked[0])
        placeholders = "gh api -X POST 'repos/{owner}/{repo}/pulls/5/ccr/ready_for_review'"
        self.assertEqual(ready_check.evaluate(bash(placeholders, self.repo())), unmarked)

    def test_api_calls_outside_the_orgs_say_nothing(self):
        fake = self.fake_gh()
        command = "gh api -X POST repos/someone/other/pulls/5/ccr/ready_for_review"
        self.assertEqual(ready_check.evaluate(bash(command, self.repo())), [])
        self.assertEqual(fake.calls, [])

    def run_main(self, payload):
        stdout = io.StringIO()
        with (
            unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(payload))),
            unittest.mock.patch("sys.stdout", stdout),
        ):
            self.assertEqual(ready_check.main(), 0)
        return stdout.getvalue()

    def test_unreviewed_pr_must_go_ready_again(self):
        self.fake_gh()
        texts = ready_check.evaluate(bash("gh pr ready 5", self.repo()))
        self.assertIn("mark it ready again", texts[0])

    def test_text_reaches_claude_after_the_call(self):
        self.fake_gh()
        output = json.loads(self.run_main(bash("gh pr ready", self.repo())))["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PostToolUse")
        self.assertIn("workflow:review", output["additionalContext"])

    def test_gh_error_is_reported(self):
        self.fake_gh(error="HTTP 502")
        output = json.loads(self.run_main(bash("gh pr ready", self.repo())))
        self.assertIn("HTTP 502", output["hookSpecificOutput"]["additionalContext"])

    def test_no_output_for_other_commands(self):
        self.assertEqual(self.run_main(bash("gh pr view 5", self.repo())), "")


class TestHookEvents(unittest.TestCase):
    def test_no_pre_tool_use_hook(self):
        # /steward does not start when a plugin has a PreToolUse hook on shell commands.
        config = json.loads((ROOT / "hooks" / "hooks.json").read_text())
        self.assertEqual(
            set(config["hooks"]), {"PostToolUse", "PostToolUseFailure", "SessionStart"}
        )


class TestPrFlow(RepoTest):
    URL = "https://github.com/84codes/machines/pull/7\n"

    def test_draft_in_org_repo_starts_review(self):
        found = pr_flow.created_draft(bash("gh pr create --draft --fill", self.repo(), self.URL))
        self.assertEqual(found, (("84codes", "machines"), "7", self.URL.strip()))

    def test_draft_opened_with_gh_api_starts_review(self):
        expected = (("84codes", "machines"), "7", self.URL.strip())
        cwd = self.repo()
        self.fake_gh(draft=True)
        commands = (
            f"{API_CREATE} -F draft=true",
            "gh api --method POST /repos/84codes/machines/pulls --input body.json --jq .number",
            "gh api -XPOST repos/84codes/machines/pulls --input=body.json",
        )
        for command, output in zip(commands, (self.URL, "7\n", self.URL)):
            self.assertEqual(pr_flow.created_draft(bash(command, cwd, output)), expected, command)
        failed = bash(API_CREATE, cwd, "Validation Failed (HTTP 422)")
        self.assertIsNone(pr_flow.created_draft(failed))
        self.fake_gh(draft=False)
        self.assertIsNone(pr_flow.created_draft(bash(API_CREATE, cwd, self.URL)))

    def main_context(self, command):
        payload = json.dumps(bash(command, self.repo(), self.URL))
        stdout = io.StringIO()
        with (
            unittest.mock.patch("sys.stdin", io.StringIO(payload)),
            unittest.mock.patch("sys.stdout", stdout),
        ):
            self.assertEqual(pr_flow.main(), 0)
        return json.loads(stdout.getvalue())["hookSpecificOutput"]["additionalContext"]

    def test_failed_lookup_reaches_claude(self):
        self.fake_gh(error="HTTP 502")
        context = self.main_context(API_CREATE)
        self.assertIn("HTTP 502", context)
        self.assertIn("workflow:review", context)

    def test_main_prints_the_steps(self):
        context = self.main_context("gh pr create -d")
        self.assertIn("workflow:review", context)
        self.assertIn("gh pr ready 7 -R 84codes/machines", context)

    def test_no_review_outside_orgs_non_draft_or_failed_create(self):
        other = "https://github.com/someone/other/pull/7"
        cases = [
            bash("gh pr create --draft", self.repo(), other),
            bash("gh pr create", self.repo(), self.URL),
            bash("gh pr create --draft", self.repo(), "error: no commits"),
            bash("gh pr view --draft", self.repo(), self.URL),
        ]
        for payload in cases:
            self.assertIsNone(pr_flow.created_draft(payload), payload)


class TestSessionRules(RepoTest):
    def test_org_repo_gets_org_and_language_rules(self):
        text = session_rules.rules_for(str(self.repo(files=("Gemfile", "package.json"))))
        self.assertIn("# 84codes workflow rules", text)
        self.assertIn("# Ruby rules", text)
        self.assertIn("# Node rules", text)
        self.assertNotIn("# Crystal rules", text)

    def test_outside_repo_and_no_repo_get_nothing(self):
        self.assertEqual(session_rules.rules_for(str(self.repo(OUTSIDE))), "")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(session_rules.rules_for(tmp), "")


class TestPushCheck(RepoTest):
    def commit(self, path, name, lines):
        (path / name).write_text("".join(f"{line}\n" for line in lines))
        git(path, "add", name)
        git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)
        return self.head(path)

    def head(self, path):
        return REAL_RUN(["git", "rev-parse", "HEAD"], str(path))

    def ready_pr(self, draft="false", remote=ORG_REPO):
        """A checkout whose branch `fix` has a PR. The body names the first commit as reviewed."""
        path = self.repo(remote)
        bare = tempfile.TemporaryDirectory()
        self.addCleanup(bare.cleanup)
        git(bare.name, "init", "-q", "--bare")
        # remote_repo reads the URL, and fetch and push go to the local copy.
        git(path, "config", f"url.{bare.name}.insteadOf", remote)
        common_url = unittest.mock.patch.object(
            common, "remote_repo", lambda _: common.parse_slug(remote.split(":")[-1])
        )
        common_url.start()
        self.addCleanup(common_url.stop)
        self.commit(path, "base.txt", range(5))
        git(path, "push", "-q", "-u", "origin", "main")
        git(path, "checkout", "-q", "-b", "fix")
        reviewed = self.commit(path, "a.txt", range(200))
        git(path, "push", "-q", "-u", "origin", "fix")
        note = f"<!-- workflow-review: {reviewed} 1 round(s), 0 Important finding(s) fixed -->"
        fake = self.fake_gh(pull=f"7 {draft} main\nText\n\n{note}")
        return path, reviewed, fake

    def push(self, path, *flags):
        git(path, "push", "-q", *flags)
        return push_check.evaluate(bash("git add -A && git push", path))

    def test_large_fix_after_ready_asks_for_a_review_of_the_fix(self):
        path, reviewed, _ = self.ready_pr()
        self.commit(path, "b.txt", range(26))
        [text] = self.push(path)
        self.assertIn("https://github.com/84codes/machines/pull/7", text)
        self.assertIn("26 changed lines", text)
        self.assertIn(f"`since {reviewed} origin/main`", text)

    def test_small_fixes_add_up(self):
        path, _, _ = self.ready_pr()
        self.commit(path, "b.txt", range(20))
        self.assertEqual(self.push(path), [])
        self.commit(path, "c.txt", range(20))
        self.assertIn("40 changed lines", self.push(path)[0])

    def test_rebase_and_merge_of_the_base_do_not_count(self):
        path, _, _ = self.ready_pr()
        git(path, "checkout", "-q", "main")
        self.commit(path, "main.txt", range(300))
        git(path, "push", "-q", "origin", "main")
        git(path, "checkout", "-q", "fix")
        who = ("-c", "user.name=t", "-c", "user.email=t@t")
        git(path, *who, "merge", "-q", "--no-edit", "main")
        self.assertEqual(self.push(path), [])
        git(path, "reset", "-q", "--hard", "HEAD^")
        git(path, *who, "rebase", "-q", "main")
        self.assertEqual(self.push(path, "--force"), [])

    def test_push_and_ready_in_one_command_is_left_to_ready_check(self):
        path, _, _ = self.ready_pr()
        self.commit(path, "b.txt", range(150))
        git(path, "push", "-q")
        self.assertEqual(push_check.evaluate(bash("git push && gh pr ready 7", path)), [])

    def test_rename_does_not_count(self):
        path, _, _ = self.ready_pr()
        git(path, "mv", "a.txt", "z.txt")
        self.commit(path, "b.txt", range(3))
        self.assertEqual(self.push(path), [])

    def test_a_newer_local_mark_counts_when_the_note_is_old(self):
        path, _, _ = self.ready_pr()
        common.mark(str(path), self.commit(path, "b.txt", range(150)), "test")
        self.assertEqual(self.push(path), [])
        self.commit(path, "c.txt", range(10))
        self.assertEqual(self.push(path), [])

    def test_push_without_its_own_upstream_is_checked(self):
        path, _, _ = self.ready_pr()
        for number, upstream in enumerate(["--unset-upstream", "--set-upstream-to=origin/main"]):
            self.commit(path, f"{number}.txt", range(150))
            git(path, "branch", upstream)
            self.assertEqual(len(self.push(path, "origin", "fix")), 1, upstream)

    def test_clone_of_one_branch_is_checked(self):
        path, _, _ = self.ready_pr()
        git(path, "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
        git(path, "update-ref", "-d", "refs/remotes/origin/fix")
        self.commit(path, "b.txt", range(150))
        self.assertEqual(len(self.push(path)), 1)

    def test_draft_failed_push_and_outside_repo_say_nothing(self):
        path, _, _ = self.ready_pr(draft="true")
        self.commit(path, "b.txt", range(150))
        self.assertEqual(self.push(path), [])
        path, _, fake = self.ready_pr()
        self.commit(path, "b.txt", range(150))
        self.assertEqual(push_check.evaluate(bash("git push", path)), [])
        self.assertEqual(fake.calls, [])
        path, _, fake = self.ready_pr(remote="git@github.com:someone/other.git")
        self.commit(path, "b.txt", range(150))
        self.assertEqual(self.push(path), [])
        self.assertEqual(fake.calls, [])

    def test_push_directory(self):
        for command, want in {
            "git push": "/x",
            "git -C sub push origin main": "/x/sub",
            "git -c a=b push": "/x",
            "timeout 60 git push": "/x",
            "then git push)": "/x",
            "git stash push": None,
            "gh pr view": None,
        }.items():
            self.assertEqual(push_check.push_directory(command.split(), "/x"), want, command)

    def test_failed_lookup_reaches_claude(self):
        path, _, _ = self.ready_pr()
        self.commit(path, "b.txt", range(150))
        git(path, "push", "-q")
        self.fake_gh(error="HTTP 502")
        # A failed call has no tool_response.
        payload = {**bash("git push && false", path), "hook_event_name": "PostToolUseFailure"}
        del payload["tool_response"]
        with (
            unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(payload))),
            unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            self.assertEqual(push_check.main(), 0)
        output = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PostToolUseFailure")
        self.assertIn("HTTP 502", output["additionalContext"])


class TestMarkReviewed(RepoTest):
    def pushed_repo(self):
        path = self.repo()
        bare = tempfile.TemporaryDirectory()
        self.addCleanup(bare.cleanup)
        git(bare.name, "init", "-q", "--bare")
        git(path, "remote", "add", "pushto", bare.name)
        (path / "a.txt").write_text("a")
        git(path, "add", "a.txt")
        git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
        git(path, "push", "-q", "-u", "pushto", "main")
        return path

    def test_marks_the_pushed_head_and_writes_it_in_the_pr_body(self):
        old = f"<!-- workflow-review: {'a' * 40} 1 round(s) -->"
        fake = self.fake_gh(pull=f"7 true main\nSee `<!-- workflow-review: x -->`.\n\n{old}")
        path = self.pushed_repo()
        sha = REAL_RUN(["git", "rev-parse", "HEAD"], str(path))
        message = mark_reviewed.mark(str(path), rounds=2, fixed=1)
        self.assertIn(sha[:7], message)
        self.assertIn(sha, common.reviewed(str(path)))
        self.assertTrue((path / ".git" / "claude-review").is_file())
        lookup, patch = fake.calls
        self.assertIn("head=84codes:main", lookup)
        self.assertIn("repos/84codes/machines/pulls/7", patch)
        note = f"<!-- workflow-review: {sha} 2 round(s), 1 Important finding(s) fixed -->"
        self.assertIn(f"body=See `<!-- workflow-review: x -->`.\n\n{note}", patch)

    def test_failed_note_keeps_the_marker_and_says_so(self):
        for gh in ({"error": "HTTP 403"}, {"pull": ""}):
            self.fake_gh(**gh)
            path = self.pushed_repo()
            message = mark_reviewed.mark(str(path), 1, 0)
            self.assertIn("NOT SET", message)
            self.assertIn(gh.get("error", "no open PR"), message)
            self.assertEqual(len(common.reviewed(str(path))), 1)

    def test_worktrees_share_the_marker(self):
        self.fake_gh()
        path = self.pushed_repo()
        sha = REAL_RUN(["git", "rev-parse", "HEAD"], str(path))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        other = Path(tmp.name) / "wt"
        git(path, "worktree", "add", "-q", "--detach", str(other))
        self.addCleanup(git, path, "worktree", "remove", "--force", str(other))
        mark_reviewed.mark(str(path), 1, 0)
        self.assertIn(sha, common.reviewed(str(other)))

    def test_refuses_uncommitted_changes(self):
        path = self.pushed_repo()
        (path / "a.txt").write_text("changed")
        with self.assertRaisesRegex(common.GhError, "uncommitted"):
            mark_reviewed.mark(str(path), 1, 0)
        self.assertEqual(common.reviewed(str(path)), set())

    def test_refuses_unpushed_head(self):
        path = self.pushed_repo()
        git(
            path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b", "--allow-empty"
        )
        with self.assertRaisesRegex(common.GhError, "not pushed"):
            mark_reviewed.mark(str(path), 1, 0)
        self.assertEqual(common.reviewed(str(path)), set())


if __name__ == "__main__":
    unittest.main()
