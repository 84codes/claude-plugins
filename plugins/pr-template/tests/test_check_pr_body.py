import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).parent
SCRIPT = HERE.parent / "hooks" / "check_pr_body.py"
sys.path.insert(0, str(SCRIPT.parent))

import check_pr_body as hook  # noqa: E402

ORG_TEMPLATE = (HERE / "fixtures" / "org_template.md").read_text()
REPO_TEMPLATE = "## Summary\n\n_Say what changed and why it matters here._\n\n## Risk\n"

GOOD_BODY = """### WHY are these changes introduced?
Customers hit a timeout.

### WHAT is this pull request doing?
Raises the timeout.

### HOW was this pull request tested?
Specs pass.

### WHERE should the reviewer look?
Nothing special."""


def fetcher(templates):
    """Fake template lookup: {(owner, repo, directory): text}."""
    calls = []

    def fetch(owner, repo, directory):
        calls.append((owner, repo, directory))
        return templates.get((owner, repo, directory))

    fetch.calls = calls
    return fetch


ORG_ONLY = fetcher({("84codes", ".github", ""): ORG_TEMPLATE})


def bash(command, cwd="/nonexistent"):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}


def heredoc_create(body, repo="84codes/api"):
    return f"gh pr create -R {repo} --title t --body \"$(cat <<'EOF'\n{body}\nEOF\n)\""


class GhPrCreate(unittest.TestCase):
    def test_body_with_all_headings_passes(self):
        self.assertEqual(hook.evaluate(bash(heredoc_create(GOOD_BODY)), ORG_ONLY), [])

    def test_default_claude_body_is_blocked(self):
        body = "## Summary\n- Raise timeout\n\n## Test plan\n- [x] specs"
        reasons = hook.evaluate(bash(heredoc_create(body)), ORG_ONLY)
        self.assertEqual(len(reasons), 1)
        self.assertIn("missing heading: WHY are these changes introduced?", reasons[0])

    def test_leftover_guidance_is_blocked(self):
        body = GOOD_BODY + "\n_The problem and who has it, with a link to the source (issue_"
        reasons = hook.evaluate(bash(heredoc_create(body)), ORG_ONLY)
        self.assertIn("template text left in: The problem and who has it", reasons[0])

    def test_leftover_html_comment_is_blocked(self):
        body = (
            GOOD_BODY + "\n<!--\nReplace the italic text under each heading with your answer.\n-->"
        )
        reasons = hook.evaluate(bash(heredoc_create(body)), ORG_ONLY)
        self.assertIn("template text left in: Replace the italic text", reasons[0])

    def test_leftover_short_html_comment_is_blocked(self):
        fetch = fetcher({("84codes", ".github", ""): ORG_TEMPLATE + "\n<!--\nTODO\n-->\n"})
        reasons = hook.evaluate(bash(heredoc_create(GOOD_BODY + "\n<!-- TODO -->")), fetch)
        self.assertIn("template text left in: TODO...", reasons[0])
        self.assertEqual(hook.evaluate(bash(heredoc_create(GOOD_BODY + "\nTODO: none")), fetch), [])

    def test_escaped_short_html_comment_is_blocked(self):
        fetch = fetcher({("84codes", ".github", ""): "<!--\nTODO\n-->\n"})
        ansi_c = "gh pr create -R 84codes/api -b $'<!--\\nTODO\\n-->'"
        self.assertIn("template text left in: TODO...", hook.evaluate(bash(ansi_c), fetch)[0])
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "body.json").write_text(json.dumps({"body": "<!--\nTODO\n-->"}))
            cmd = "gh api -X PATCH repos/84codes/api/pulls/12 --input body.json"
            self.assertIn("left in: TODO...", hook.evaluate(bash(cmd, cwd=tmp), fetch)[0])

    def test_fill_without_body_is_blocked(self):
        self.assertTrue(hook.evaluate(bash("gh pr create -R 84codes/api --fill"), ORG_ONLY))

    def test_web_is_allowed(self):
        self.assertEqual(hook.evaluate(bash("gh pr create -R 84codes/api --web"), ORG_ONLY), [])

    def test_body_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "body.md").write_text(GOOD_BODY)
            cmd = "gh pr create -R 84codes/api -t t --body-file body.md"
            self.assertEqual(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY), [])
            Path(tmp, "body.md").write_text("## Summary\nstuff")
            self.assertTrue(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY))

    def test_body_file_deleted_by_the_command_is_skipped(self):
        # The hook runs after the command, so the body file can be gone by then.
        for cmd in (
            "gh pr create -R 84codes/api -t t --body-file b.md && rm b.md",
            "gh api -X PATCH repos/84codes/api/pulls/12 -F body=@b.md; rm b.md",
            "gh api -X PATCH repos/84codes/api/pulls/12 --input b.json; rm b.json",
        ):
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY), [], cmd)

    def test_body_file_from_shell_variable_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "body.md").write_text(GOOD_BODY)
            for cmd in (
                f"F={tmp}/body.md; gh pr create -R 84codes/api -t t --body-file $F",
                f'F={tmp}/body.md && gh pr create -R 84codes/api --body-file "${{F}}"',
                f"export F={tmp}/body.md; gh pr create -R 84codes/api --body-file $F",
            ):
                self.assertEqual(hook.evaluate(bash(cmd), ORG_ONLY), [], cmd)

    def test_chained_command_is_checked(self):
        cmd = "git push -u origin HEAD && gh pr create -R 84codes/api --body 'short'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_unbalanced_quote_in_heredoc_is_still_checked(self):
        cmd = "gh pr create -R 84codes/api --body-file - <<'EOF'\n## Summary\nit's done\nEOF"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_newline_separated_command_is_checked(self):
        cmd = "git push -u origin HEAD\ngh pr create -R 84codes/api --title t --body 'x'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_line_continuation_keeps_one_command(self):
        cmd = "gh pr create -R 84codes/api \\\n  --title t \\\n  --body 'x'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_inline_comment_does_not_hide_next_line(self):
        cmd = "git push -u origin HEAD  # push branch\ngh pr create -R 84codes/api --body x"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_continuation_with_unbalanced_heredoc_quote(self):
        cmd = "gh pr edit 12 \\\n  -R 84codes/api --body-file - <<'EOF'\nit's short\nEOF"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_exported_gh_repo_is_used(self):
        cmd = "export GH_REPO=cloudamqp/api; gh pr create --title t --body x"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_env_prefix_is_skipped_and_gh_repo_used(self):
        cmd = "GH_REPO=84codes/api gh pr create --title t --body x"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_body_file_in_home_is_read(self):
        with tempfile.TemporaryDirectory() as home:
            Path(home, "body.md").write_text(GOOD_BODY)
            cmd = "gh pr create -R 84codes/api -t t --body-file ~/body.md"
            with unittest.mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(hook.evaluate(bash(cmd, cwd="/"), ORG_ONLY), [])

    def test_heading_text_without_heading_syntax_is_blocked(self):
        body = GOOD_BODY.replace(
            "### WHY are these changes introduced?", "WHY are these changes introduced?"
        )
        reasons = hook.evaluate(bash(heredoc_create(body)), ORG_ONLY)
        self.assertIn("missing heading: WHY are these changes introduced?", reasons[0])

    def test_asterisk_guidance_is_blocked(self):
        template = "## Summary\n\n*Describe the change and the reason for it.*\n"
        fetch = fetcher({("84codes", "api", ".github"): template})
        body = "## Summary\n*Describe the change and the reason for it.*"
        self.assertTrue(hook.evaluate(bash(heredoc_create(body)), fetch))


class Scope(unittest.TestCase):
    def test_enterprise_org_without_own_default_uses_84codes_default(self):
        cmd = "gh pr create -R cloudamqp/api --body 'anything'"
        reasons = hook.evaluate(bash(cmd), ORG_ONLY)
        self.assertIn(
            "cloudamqp/api: missing heading: WHY are these changes introduced?", reasons[0]
        )

    def test_enterprise_org_default_wins_over_84codes_default(self):
        fetch = fetcher(
            {
                ("cloudamqp", ".github", ""): REPO_TEMPLATE,
                ("84codes", ".github", ""): ORG_TEMPLATE,
            }
        )
        cmd = "gh pr create -R CloudAMQP/api --body '## Summary\nx\n## Risk\nLow'"
        self.assertEqual(hook.evaluate(bash(cmd), fetch), [])
        reasons = hook.evaluate(bash("gh pr create -R cloudamqp/api --body x"), fetch)
        self.assertIn("missing heading: Summary", reasons[0])

    def test_other_owner_is_ignored(self):
        cmd = "gh pr create -R randenab/api --body 'anything'"
        fetch = fetcher({})
        self.assertEqual(hook.evaluate(bash(cmd), fetch), [])
        self.assertEqual(fetch.calls, [])

    def test_owner_match_ignores_case(self):
        self.assertTrue(hook.evaluate(bash(heredoc_create("x", repo="84Codes/api")), ORG_ONLY))

    def test_repo_template_wins_over_org_default(self):
        fetch = fetcher(
            {
                ("84codes", "api", ".github"): REPO_TEMPLATE,
                ("84codes", ".github", ""): ORG_TEMPLATE,
            }
        )
        good = "## Summary\nRaises the timeout.\n## Risk\nLow"
        self.assertEqual(hook.evaluate(bash(heredoc_create(good)), fetch), [])
        reasons = hook.evaluate(bash(heredoc_create(GOOD_BODY)), fetch)
        self.assertIn("missing heading: Summary", reasons[0])

    def test_no_template_anywhere_allows(self):
        self.assertEqual(hook.evaluate(bash(heredoc_create("x")), fetcher({})), [])

    def test_unrelated_gh_commands_skip_lookup(self):
        fetch = fetcher({})
        for cmd in ("gh pr view 12", "gh pr edit 12 --add-label bug", "gh api repos/84codes/x"):
            self.assertEqual(hook.evaluate(bash(cmd), fetch), [], cmd)
        self.assertEqual(fetch.calls, [])

    def test_repo_from_git_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            url = "git@github.com:84codes/api.git"
            subprocess.run(["git", "-C", tmp, "remote", "add", "origin", url], check=True)
            self.assertTrue(hook.evaluate(bash("gh pr create --body 'x'", cwd=tmp), ORG_ONLY))

    def test_cd_before_gh_uses_that_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp, "api")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            url = "https://github.com/84codes/api"
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", url], check=True)
            cmd = "cd api && gh pr create --body 'x'"
            self.assertTrue(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY))


class GhPrEditAndApi(unittest.TestCase):
    def test_edit_with_bad_body_is_blocked(self):
        cmd = "gh pr edit 12 -R 84codes/api --body 'short'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_values_attached_to_short_flags_are_read(self):
        create = "gh pr create -R84codes/api -b'## Summary'"
        edit = "gh pr edit 1 -R=84codes/api -b'## Summary'"
        for command in (create, edit):
            self.assertTrue(hook.evaluate(bash(command), ORG_ONLY), command)

    def test_option_value_that_looks_like_a_short_flag_is_not_read(self):
        command = "gh pr create -R84codes/api --title '-F flag support' --body short"
        self.assertTrue(hook.evaluate(bash(command), ORG_ONLY))

    def test_attached_flag_after_a_valueless_option_is_read(self):
        command = "gh pr create --no-maintainer-edit -R84codes/api --body short"
        self.assertTrue(hook.evaluate(bash(command), ORG_ONLY))

    def test_edit_by_url_uses_url_repo(self):
        cmd = "gh pr edit https://github.com/84codes/api/pull/12 --body 'x'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))
        other = "gh pr edit https://github.com/randenab/api/pull/12 --body 'x'"
        self.assertEqual(hook.evaluate(bash(other), ORG_ONLY), [])

    def test_api_create_is_checked(self):
        bad = "gh api repos/84codes/api/pulls -f title=t -f head=x -f base=main -f body='short'"
        self.assertTrue(hook.evaluate(bash(bad), ORG_ONLY))
        good = f'gh api repos/84codes/api/pulls -f title=t -f body="{GOOD_BODY}"'
        self.assertEqual(hook.evaluate(bash(good), ORG_ONLY), [])

    def test_api_update_is_checked(self):
        cmd = "gh api -X PATCH repos/84codes/api/pulls/12 -f body='short'"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_api_placeholders_use_git_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            url = "https://github.com/84codes/api.git"
            subprocess.run(["git", "-C", tmp, "remote", "add", "origin", url], check=True)
            cmd = "gh api repos/{owner}/{repo}/pulls -f title=t -f body='short'"
            self.assertTrue(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY))

    def test_api_long_field_form_is_checked(self):
        cmd = "gh api repos/84codes/api/pulls -f title=t --field=body=short"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_api_placeholders_use_gh_repo_prefix(self):
        cmd = "GH_REPO=84codes/api gh api repos/{owner}/{repo}/pulls -f body=short"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_api_input_without_body_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "title.json").write_text('{"title": "New title"}')
            cmd = "gh api -X PATCH repos/84codes/api/pulls/12 --input title.json"
            self.assertEqual(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY), [])
            Path(tmp, "body.json").write_text('{"body": "short"}')
            cmd = "gh api -X PATCH repos/84codes/api/pulls/12 --input body.json"
            self.assertTrue(hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY))

    def test_api_create_without_body_is_blocked(self):
        cmd = "gh api repos/84codes/api/pulls -f title=t -f head=x -f base=main"
        self.assertTrue(hook.evaluate(bash(cmd), ORG_ONLY))

    def test_api_list_with_query_fields_is_ignored(self):
        cmd = "gh api -X GET repos/84codes/api/pulls -f state=open"
        self.assertEqual(hook.evaluate(bash(cmd), ORG_ONLY), [])
        self.assertEqual(hook.evaluate(bash("gh api repos/84codes/api/pulls"), ORG_ONLY), [])

    def test_api_comment_is_ignored(self):
        cmd = "gh api repos/84codes/api/pulls/12/comments -f body='nit'"
        self.assertEqual(hook.evaluate(bash(cmd), ORG_ONLY), [])


class McpTools(unittest.TestCase):
    def payload(self, body, tool="mcp__github__create_pull_request"):
        return {"tool_name": tool, "tool_input": {"owner": "84codes", "repo": "api", "body": body}}

    def test_good_body_passes(self):
        self.assertEqual(hook.evaluate(self.payload(GOOD_BODY), ORG_ONLY), [])

    def test_bad_body_is_blocked(self):
        tool = "mcp__github__update_pull_request"
        self.assertTrue(hook.evaluate(self.payload("short", tool), ORG_ONLY))

    def test_create_without_body_is_blocked(self):
        payload = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"owner": "84codes", "repo": "api", "title": "t"},
        }
        self.assertTrue(hook.evaluate(payload, ORG_ONLY))

    def test_update_without_body_is_allowed(self):
        payload = {
            "tool_name": "mcp__github__update_pull_request",
            "tool_input": {"owner": "84codes", "repo": "api", "title": "t"},
        }
        self.assertEqual(hook.evaluate(payload, ORG_ONLY), [])


class LookupBudget(unittest.TestCase):
    def test_spent_budget_fails_closed_without_calling_gh(self):
        with (
            unittest.mock.patch.object(hook, "DEADLINE", 0.0),
            self.assertRaises(hook.TemplateLookupError),
        ):
            hook.gh_api("repos/84codes/api/contents/.github")


def git_checkout(root, remote="https://github.com/84codes/api.git"):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin", remote], check=True)


class LocalTemplate(unittest.TestCase):
    def test_local_template_is_used_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            git_checkout(tmp)
            Path(tmp, ".github").mkdir()
            Path(tmp, ".github", "PULL_REQUEST_TEMPLATE.md").write_text(REPO_TEMPLATE)
            fetch = fetcher({})
            reasons = hook.evaluate(bash("gh pr create --body 'x'", cwd=tmp), fetch)
            self.assertIn("missing heading: Summary", reasons[0])
            self.assertEqual(fetch.calls, [])

    def test_checkout_without_template_goes_to_org_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            git_checkout(tmp)
            fetch = fetcher({("84codes", ".github", ""): ORG_TEMPLATE})
            self.assertTrue(hook.evaluate(bash("gh pr create --body 'x'", cwd=tmp), fetch))
            self.assertNotIn("api", {repo for _, repo, _ in fetch.calls})

    def test_checkout_of_another_repo_is_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            git_checkout(tmp, remote="https://github.com/84codes/other.git")
            Path(tmp, "pull_request_template.md").write_text(REPO_TEMPLATE)
            cmd = "gh pr create -R 84codes/api --body 'x'"
            reasons = hook.evaluate(bash(cmd, cwd=tmp), ORG_ONLY)
            self.assertIn("missing heading: WHY are these changes introduced?", reasons[0])


class OrgTemplateFetch(unittest.TestCase):
    def response(self, text):
        mock = unittest.mock.MagicMock()
        mock.__enter__.return_value.read.return_value = text.encode()
        return mock

    def not_found(self, url, timeout):
        raise hook.urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())

    def test_org_template_is_read_without_gh(self):
        def urlopen(url, timeout):
            if url.endswith("/HEAD/pull_request_template.md"):
                return self.response(ORG_TEMPLATE)
            return self.not_found(url, timeout)

        with (
            unittest.mock.patch.object(hook.urllib.request, "urlopen", urlopen),
            unittest.mock.patch.object(hook, "gh_api", side_effect=AssertionError("gh")),
            unittest.mock.patch.object(hook, "RAW_REACHABLE", True),
        ):
            self.assertIsNone(hook.fetch_template("84codes", ".github", ".github"))
            self.assertEqual(hook.fetch_template("84codes", ".github", ""), ORG_TEMPLATE)

    def test_unreachable_raw_host_falls_back_to_gh(self):
        def urlopen(url, timeout):
            raise hook.urllib.error.URLError("blocked by proxy")

        with (
            unittest.mock.patch.object(hook.urllib.request, "urlopen", urlopen),
            unittest.mock.patch.object(hook, "gh_api", return_value=None) as gh_api,
            unittest.mock.patch.object(hook, "RAW_REACHABLE", True),
        ):
            self.assertIsNone(hook.fetch_template("84codes", ".github", ""))
            gh_api.assert_called_once()

    def test_unreachable_raw_host_is_tried_once(self):
        calls = []

        def urlopen(url, timeout):
            calls.append(url)
            raise hook.urllib.error.URLError("timed out")

        with (
            unittest.mock.patch.object(hook.urllib.request, "urlopen", urlopen),
            unittest.mock.patch.object(hook, "gh_api", return_value=None),
            unittest.mock.patch.object(hook, "RAW_REACHABLE", True),
        ):
            for directory in hook.TEMPLATE_DIRS:
                hook.fetch_template("84codes", ".github", directory)
        self.assertEqual(len(calls), 1)


class Script(unittest.TestCase):
    def run_script(self, payload):
        return subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
        )

    def test_non_pr_command_exits_zero_without_network(self):
        proc = self.run_script(bash("gh run list"))
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))

    def test_other_tool_exits_zero(self):
        proc = self.run_script({"tool_name": "Read", "tool_input": {"file_path": "/x"}})
        self.assertEqual(proc.returncode, 0)


class HookEvents(unittest.TestCase):
    def test_no_pre_tool_use_hook(self):
        # /steward does not start when a plugin has a PreToolUse hook on shell commands.
        config = json.loads((HERE.parent / "hooks" / "hooks.json").read_text())
        self.assertEqual(set(config["hooks"]), {"PostToolUse", "SessionStart"})


class SessionStartRules(unittest.TestCase):
    def test_every_start_prints_the_rules_and_logs_the_source(self):
        root = HERE.parent
        config = json.loads((root / "hooks" / "hooks.json").read_text())
        entry = config["hooks"]["SessionStart"][0]
        self.assertNotIn("matcher", entry)
        with tempfile.TemporaryDirectory() as data:
            env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(root), "CLAUDE_PLUGIN_DATA": data}
            proc = subprocess.run(
                ["sh", "-c", entry["hooks"][0]["command"]],
                input=json.dumps({"source": "fork", "session_id": "s1"}),
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            log = (Path(data) / "session-start.log").read_text()
        self.assertEqual(proc.stdout, (root / "pr-descriptions.md").read_text())
        self.assertRegex(log, r"^\S+ fork s1\n$")


if __name__ == "__main__":
    unittest.main()
