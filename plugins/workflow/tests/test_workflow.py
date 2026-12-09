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
import ready_check  # noqa: E402
import session_rules  # noqa: E402

ORG_REPO = "git@github.com:84codes/machines.git"
OUTSIDE = "https://github.com/someone/other.git"
REAL_RUN = common.run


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

    def __init__(self, state="success", sha="abc1234def", error=None):
        self.state, self.sha, self.error, self.calls = state, sha, error, []

    def __call__(self, cmd, cwd=".", timeout=20):
        if cmd[0] != "gh":
            return REAL_RUN(cmd, cwd, timeout)
        self.calls.append(cmd)
        if self.error:
            raise common.GhError(self.error)
        if cmd[1:3] == ["pr", "view"]:
            args = cmd[3 : cmd.index("--json")]
            positional = [a for i, a in enumerate(args) if a != "-R" and args[i - 1] != "-R"]
            if "-R" in args and not positional:
                raise common.GhError("argument required when using the --repo flag")
            return self.sha
        return self.state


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
        segs = common.segments("cd sub && FOO=1 gh pr ready; ls", "/base")
        self.assertEqual(segs, [(["gh", "pr", "ready"], "/base/sub"), (["ls"], "/base/sub")])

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
    def test_repo_outside_the_orgs_is_not_checked(self):
        fake = self.fake_gh(state="missing")
        payload = bash("gh pr ready", self.repo(OUTSIDE))
        self.assertEqual(ready_check.evaluate(payload), [])
        self.assertEqual(fake.calls, [])

    def test_create_without_draft_warns(self):
        reasons = ready_check.evaluate(bash("gh pr create --fill", self.repo()))
        self.assertIn("--draft", reasons[0])

    def test_draft_create_passes(self):
        for flag in ("--draft", "-d"):
            self.assertEqual(ready_check.evaluate(bash(f"gh pr create {flag}", self.repo())), [])

    def test_ready_with_review_status_passes(self):
        fake = self.fake_gh(state="success")
        self.assertEqual(ready_check.evaluate(bash("gh pr ready 5", self.repo())), [])
        self.assertIn("5", fake.calls[0])
        self.assertIn("repos/84codes/machines/commits/abc1234def/status", fake.calls[1])

    def test_ready_without_review_status_warns(self):
        self.fake_gh(state="missing")
        reasons = ready_check.evaluate(bash("gh pr ready", self.repo()))
        self.assertIn("abc1234", reasons[0])
        self.assertIn("workflow:review", reasons[0])

    def test_bare_ready_on_reviewed_branch_passes(self):
        self.fake_gh(state="success")
        self.assertEqual(ready_check.evaluate(bash("gh pr ready", self.repo())), [])

    def test_draft_false_is_not_a_draft(self):
        reasons = ready_check.evaluate(bash("gh pr create --draft=false", self.repo()))
        self.assertEqual(len(reasons), 1)

    def test_undo_false_is_checked(self):
        self.fake_gh(state="missing")
        self.assertEqual(
            len(ready_check.evaluate(bash("gh pr ready --undo=false", self.repo()))), 1
        )

    def test_ready_undo_passes(self):
        fake = self.fake_gh(state="missing")
        self.assertEqual(ready_check.evaluate(bash("gh pr ready --undo", self.repo())), [])
        self.assertEqual(fake.calls, [])

    def test_repo_flag_and_url_select_the_repo(self):
        self.fake_gh(state="missing")
        cwd = self.repo(OUTSIDE)
        for cmd in (
            "gh pr ready 5 -R 84codes/machines",
            "gh pr ready https://github.com/84codes/machines/pull/5",
        ):
            self.assertEqual(len(ready_check.evaluate(bash(cmd, cwd))), 1, cmd)
        self.assertEqual(ready_check.evaluate(bash("gh pr ready 5 -R someone/other", cwd)), [])

    def test_ready_after_cd_into_org_repo_is_checked(self):
        self.fake_gh(state="failure")
        path = self.repo()
        payload = bash(f"cd {path} && gh pr ready", "/")
        self.assertIn("found: failure", ready_check.evaluate(payload)[0])

    def run_main(self, payload):
        stdout = io.StringIO()
        with (
            unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(payload))),
            unittest.mock.patch("sys.stdout", stdout),
        ):
            self.assertEqual(ready_check.main(), 0)
        return stdout.getvalue()

    def test_warning_reaches_claude_and_never_blocks(self):
        self.fake_gh(state="missing")
        output = json.loads(self.run_main(bash("gh pr ready", self.repo())))
        self.assertIn("workflow:review", output["hookSpecificOutput"]["additionalContext"])

    def test_gh_error_is_reported_and_does_not_block(self):
        self.fake_gh(error="HTTP 502")
        output = json.loads(self.run_main(bash("gh pr ready", self.repo())))
        self.assertIn("HTTP 502", output["hookSpecificOutput"]["additionalContext"])

    def test_no_output_when_reviewed(self):
        self.fake_gh(state="success")
        self.assertEqual(self.run_main(bash("gh pr ready", self.repo())), "")


class TestPrFlow(RepoTest):
    URL = "https://github.com/84codes/machines/pull/7\n"

    def test_draft_in_org_repo_starts_review(self):
        found = pr_flow.created_draft(bash("gh pr create --draft --fill", self.repo(), self.URL))
        self.assertEqual(found, (("84codes", "machines"), "7", self.URL.strip()))

    def test_main_prints_the_steps(self):
        payload = json.dumps(bash("gh pr create -d", self.repo(), self.URL))
        stdout = io.StringIO()
        with (
            unittest.mock.patch("sys.stdin", io.StringIO(payload)),
            unittest.mock.patch("sys.stdout", stdout),
        ):
            pr_flow.main()
        context = json.loads(stdout.getvalue())["hookSpecificOutput"]["additionalContext"]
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

    def test_marks_the_pushed_head(self):
        fake = self.fake_gh()
        path = self.pushed_repo()
        sha = REAL_RUN(["git", "rev-parse", "HEAD"], str(path))
        message = mark_reviewed.mark(str(path), rounds=2, fixed=1)
        self.assertIn(sha[:7], message)
        call = fake.calls[0]
        self.assertIn(f"repos/84codes/machines/statuses/{sha}", call)
        self.assertIn("context=claude-review/local", call)
        self.assertIn("state=success", call)

    def test_refuses_uncommitted_changes(self):
        fake = self.fake_gh()
        path = self.pushed_repo()
        (path / "a.txt").write_text("changed")
        with self.assertRaisesRegex(common.GhError, "uncommitted"):
            mark_reviewed.mark(str(path), 1, 0)
        self.assertEqual(fake.calls, [])

    def test_refuses_unpushed_head(self):
        fake = self.fake_gh()
        path = self.pushed_repo()
        git(
            path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b", "--allow-empty"
        )
        with self.assertRaisesRegex(common.GhError, "not pushed"):
            mark_reviewed.mark(str(path), 1, 0)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
