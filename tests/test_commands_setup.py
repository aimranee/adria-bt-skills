"""The setup-related commands through main(): argument parsing, output, exit codes, the token never printed."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import commands, config, setup as S
from adria_bt.jira import Jira
from adria_bt.mytime import MyTime

from .fake_git import FakeGit, backend, frontend
from .fake_jira import FakeJira
from .fake_mytime import CONSTANTS
from .test_setup import TEAM

TOKEN = "ATATT-secret-token-value-1234567890"


class FakeClipboard:
    def __init__(self, content=TOKEN, clear_fails=False):
        self.content, self.clear_fails, self.cleared = content, clear_fails, False

    def read(self):
        return self.content + "\r\n"

    def clear(self):
        if self.clear_fails:
            raise OSError("no tool")
        self.cleared = True


class CommandCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.settings = Path(self.tmp.name) / "settings.json"
        for name, value in (("ADRIA_BT_HOME", str(self.home)), ("ADRIA_BT_SETTINGS", str(self.settings))):
            os.environ[name] = value
            self.addCleanup(os.environ.pop, name)
        self.fake = FakeJira()
        self.dry_flags = []
        for i in range(9, 14):
            self.fake.add_ticket(f"DEMO-{i}", f"Demo-App: ticket {i}", parent="DEMO-1")
        self.fake.mytime.functions["getTeams"] = [TEAM]
        self.git = FakeGit(backend(), frontend())
        for target, new in ((commands, {"_connect": self.connect}),):
            for name, value in new.items():
                patcher = mock.patch.object(target, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
        patcher = mock.patch.object(S, "Git", lambda: self.git)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, dry_run=False):
        self.dry_flags.append(dry_run)
        return Jira(self.fake.client(), dry_run=dry_run), MyTime(self.fake.client(), CONSTANTS)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(list(argv))
        return code, out.getvalue()


class SetupCommand(CommandCase):
    def test_setup_prints_the_report_and_exits_zero(self):
        code, out = self.run_main("setup", ".")
        self.assertEqual(code, 0)
        self.assertIn("set:", out)
        self.assertTrue(out.strip().endswith("setup complete"))
        self.assertTrue((self.home / "profile.json").exists())

    def test_dry_run_writes_nothing(self):
        code, out = self.run_main("setup", ".", "--dry-run")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("dry run: nothing is written"))
        self.assertFalse(self.home.exists())
        self.assertFalse(self.settings.exists())

    def test_incomplete_still_exits_zero_and_set_is_repeatable(self):
        self.git = FakeGit(backend(subjects=["wip"], branches=[]))
        code, out = self.run_main("setup", ".", "--set", "project=DEMO", "--set", "prefix=Demo-App")
        self.assertEqual(code, 0)
        self.assertIn("setup incomplete: 3 choice(s) left", out)  # epic, commit, branch
        self.assertIn('--set "epic=<EPIC-KEY>"', out)

    def test_a_bad_set_is_an_error_with_exit_3(self):
        code, out = self.run_main("setup", ".", "--set", "colour=red")
        self.assertEqual(code, 3)
        self.assertIn("unknown key", out)

    def test_dry_run_builds_the_jira_object_in_dry_run_mode(self):
        self.run_main("setup", ".", "--dry-run")
        self.run_main("setup", ".")
        self.assertEqual(self.dry_flags, [True, False])

    def test_no_credentials_is_an_error_with_exit_3_and_changes_nothing(self):
        def none(dry_run=False):
            raise config.ConfigError("no jira credentials; run: adria auth open jira")
        with mock.patch.object(commands, "_connect", none):
            code, out = self.run_main("setup", ".")
        self.assertEqual(code, 3)
        self.assertIn("no jira credentials", out)
        self.assertFalse(self.settings.exists())

    def test_usage_errors_exit_1_not_2_and_say_why_on_stderr(self):
        for argv in (["ticket", "move"], ["nonsense"], ["setup", "--nope"], ["auth", "set"], []):
            err = io.StringIO()
            with self.assertRaises(SystemExit, msg=argv) as ctx, contextlib.redirect_stderr(err):
                commands.main(argv)
            self.assertEqual(ctx.exception.code, 1, argv)
            self.assertIn("error:", err.getvalue())

    def test_help_still_exits_0(self):
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stdout(io.StringIO()):
            commands.main(["setup", "--help"])
        self.assertEqual(ctx.exception.code, 0)


class StatusCommand(CommandCase):
    def test_an_unconfigured_folder_lists_what_is_missing(self):
        code, out = self.run_main("status", ".")
        self.assertEqual(code, 0)
        for text in ("jira credentials: missing", "credentials protection: missing", "profile: missing",
                     "project: not configured", "demo-backend commit: missing"):
            self.assertIn(text, out)
        self.assertIn("status: not ready", out)

    def test_a_configured_folder_is_ready(self):
        config.save_credentials("jira", "me@test", TOKEN)
        self.run_main("setup", ".")
        code, out = self.run_main("status", ".")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip().endswith("status: ready"), out)
        for text in ("project: DEMO, module Demo-App, role dev", "stages: todo=To Do", "demo-backend commit: {key}: {summary}"):
            self.assertIn(text, out)
        self.assertNotIn(TOKEN, out)

    def test_status_never_touches_the_network(self):
        self.run_main("status", ".")
        self.assertEqual(self.fake.calls, [])


class AuthOpen(CommandCase):
    def test_opens_and_prints_the_token_page(self):
        with mock.patch("webbrowser.open") as opened:
            code, out = self.run_main("auth", "open", "jira")
        self.assertEqual(code, 0)
        opened.assert_called_once_with("https://id.atlassian.com/manage-profile/security/api-tokens")
        self.assertIn("https://id.atlassian.com/manage-profile/security/api-tokens", out)

    def test_only_jira(self):
        code, _ = self.run_main("auth", "open", "bitbucket")
        self.assertEqual(code, 3)


class AuthFromClipboard(CommandCase):
    def run_auth(self, clipboard, *extra):
        def client(base, email, token):
            self.seen = (email, token)
            return self.fake.client()
        with mock.patch.object(S, "Clipboard", lambda: clipboard), mock.patch.object(commands, "Client", client):
            return self.run_main("auth", "set", "jira", "--from-clipboard", *extra)

    def stored(self):
        return json.loads((self.home / "credentials.json").read_text(encoding="utf-8"))

    def test_checks_stores_and_clears_and_never_prints_the_token(self):
        clipboard = FakeClipboard()
        code, out = self.run_auth(clipboard, "--email", "me@test")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().splitlines()[-1], "stored the Jira token for Me")
        self.assertEqual(self.stored(), {"jira": {"email": "me@test", "token": TOKEN}})
        self.assertTrue(clipboard.cleared)
        self.assertEqual(self.seen, ("me@test", TOKEN), "the token is checked with the same email before it is stored")

    def deny(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))["permissions"]["deny"]

    def test_the_credentials_file_is_protected_before_the_token_is_stored(self):
        seen = []
        real_save = config.save_credentials

        def save(service, email, token):
            seen.append(S.credentials_protected(self.settings))
            real_save(service, email, token)
        with mock.patch.object(config, "save_credentials", save):
            code, out = self.run_auth(FakeClipboard(), "--email", "me@test")
        self.assertEqual((code, seen), (0, [True]), out)
        self.assertEqual(self.deny(), S.deny_rules())
        self.assertIn("credentials protection", out)

    def test_the_prompted_token_is_protected_too(self):
        seen = []
        real_save = config.save_credentials

        def save(service, email, token):
            seen.append(S.credentials_protected(self.settings))
            real_save(service, email, token)
        with mock.patch.object(config, "save_credentials", save), mock.patch.object(commands.getpass, "getpass", lambda _: TOKEN), \
                mock.patch.object(commands, "Client", lambda base, e, t: self.fake.client()):
            code, _ = self.run_main("auth", "set", "jira", "--email", "me@test")
        self.assertEqual((code, seen), (0, [True]))

    def test_a_refused_token_stores_nothing_and_protects_nothing(self):
        self.fake.reject_token = True
        self.run_auth(FakeClipboard(), "--email", "me@test")
        self.assertFalse(self.settings.exists())

    def test_an_unusable_settings_file_is_reported_and_the_token_is_still_stored(self):
        self.settings.write_text("{broken", encoding="utf-8")
        code, out = self.run_auth(FakeClipboard(), "--email", "me@test")
        self.assertEqual(code, 0)
        self.assertIn("left untouched", out)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{broken")
        self.assertEqual(self.stored()["jira"]["token"], TOKEN)

    def test_email_falls_back_to_the_stored_one_then_to_git(self):
        config.save_credentials("jira", "stored@test", "old")
        self.run_auth(FakeClipboard())
        self.assertEqual(self.stored()["jira"]["email"], "stored@test")
        (self.home / "credentials.json").unlink()
        with mock.patch.object(FakeGit, "user_email", lambda self_: "git@test"):
            self.run_auth(FakeClipboard())
        self.assertEqual(self.stored()["jira"]["email"], "git@test")

    def test_no_email_anywhere_is_an_error(self):
        with mock.patch.object(FakeGit, "user_email", lambda self_: None):
            code, out = self.run_auth(FakeClipboard())
        self.assertEqual(code, 3)
        self.assertIn("--email", out)

    def test_a_token_jira_refuses_is_not_stored_or_printed_and_the_clipboard_is_cleared(self):
        self.fake.reject_token = True
        clipboard = FakeClipboard()
        code, out = self.run_auth(clipboard, "--email", "me@test")
        self.assertEqual(code, 3)
        self.assertIn("refused", out)
        self.assertNotIn(TOKEN, out)
        self.assertFalse((self.home / "credentials.json").exists())
        self.assertTrue(clipboard.cleared, "a token that was read is never left on the clipboard")

    def test_the_clipboard_is_cleared_when_protecting_the_settings_fails(self):
        clipboard = FakeClipboard()
        with mock.patch.object(S, "protect_credentials", side_effect=OSError("read-only")):
            code, out = self.run_auth(clipboard, "--email", "me@test")
        self.assertEqual(code, 3)
        self.assertTrue(clipboard.cleared)
        self.assertFalse((self.home / "credentials.json").exists(), "nothing is stored unprotected")
        self.assertNotIn(TOKEN, out)

    def test_the_clipboard_is_cleared_when_storing_fails(self):
        clipboard = FakeClipboard()
        with mock.patch.object(config, "save_credentials", side_effect=OSError("disk full")):
            code, out = self.run_auth(clipboard, "--email", "me@test")
        self.assertEqual(code, 3)
        self.assertTrue(clipboard.cleared)
        self.assertNotIn(TOKEN, out)

    def test_a_failing_clear_never_hides_the_real_error(self):
        self.fake.reject_token = True
        code, out = self.run_auth(FakeClipboard(clear_fails=True), "--email", "me@test")
        self.assertEqual(code, 3)
        self.assertIn("refused", out)

    def test_a_clipboard_that_cannot_be_a_token_is_left_alone(self):
        for content in ("hello", "two words", "line one\nline two"):
            clipboard = FakeClipboard(content)
            self.run_auth(clipboard, "--email", "me@test")
            self.assertFalse(clipboard.cleared, content)

    def test_a_clipboard_that_is_not_a_token_is_refused_without_echoing_it(self):
        for content in ("", "two words", "line one\nline two", "x" * 600, "short"):
            clipboard = FakeClipboard(content)
            code, out = self.run_auth(clipboard, "--email", "me@test")
            self.assertEqual(code, 3, content)
            for needle in ("two words", "line one", "line two", "xxxxxxxx", "short"):  # also catches a repr() echo
                self.assertNotIn(needle, out, content)
            self.assertFalse((self.home / "credentials.json").exists())
        self.assertEqual(self.fake.calls, [], "nothing is sent to Jira for a clipboard that cannot be a token")

    def test_a_clipboard_that_cannot_be_cleared_is_reported_not_fatal(self):
        code, out = self.run_auth(FakeClipboard(clear_fails=True), "--email", "me@test")
        self.assertEqual(code, 0)
        self.assertIn("could not clear the clipboard", out)
        self.assertNotIn(TOKEN, out)


class RealConnect(unittest.TestCase):
    """commands._connect itself, which every other test replaces."""

    def test_dry_run_reaches_the_jira_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["ADRIA_BT_HOME"] = tmp
            self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")
            config.save_credentials("jira", "me@test", TOKEN)
            jira, mytime = commands._connect(True)
            self.assertTrue(jira.dry_run)
            self.assertIs(mytime.client, jira.client, "MyTime reuses the Jira client and credentials")
            self.assertFalse(commands._connect()[0].dry_run)
            self.assertFalse(commands._connect(False)[0].dry_run)


class Launchers(unittest.TestCase):
    ROOT = config.ROOT

    def test_posix_launcher_runs_the_cli_with_the_arguments(self):
        text = (self.ROOT / "bin" / "adria").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/bin/sh"))
        self.assertIn('cli/adria.py" "$@"', text)
        self.assertNotIn("\r", text, "a CR in a sh script breaks it under Git Bash")

    def test_posix_launcher_requires_python_3_9_and_says_so(self):
        text = (self.ROOT / "bin" / "adria").read_text(encoding="utf-8")
        self.assertIn("(3, 9)", text)
        self.assertIn("Python 3.9 or later", text)
        self.assertNotIn("3.8", text)

    def test_the_entry_point_says_so_in_one_line_on_an_older_python(self):
        import runpy
        import sys
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "version_info", (3, 8, 18, "final", 0)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            runpy.run_path(str(self.ROOT / "cli" / "adria.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 3)
        self.assertEqual((out.getvalue() + err.getvalue()).strip(), "adria: Python 3.9 or later is required, this is Python 3.8")

    def test_windows_launcher_runs_the_cli_with_the_arguments(self):
        text = (self.ROOT / "bin" / "adria.cmd").read_text(encoding="utf-8")
        self.assertIn("cli\\adria.py", text)
        self.assertIn("%*", text)


if __name__ == "__main__":
    unittest.main()
