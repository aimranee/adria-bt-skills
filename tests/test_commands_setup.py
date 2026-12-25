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
        self.claude_json = Path(self.tmp.name) / "claude.json"  # absent until a test writes it
        for name, value in (("ADRIA_BT_HOME", str(self.home)), ("ADRIA_BT_SETTINGS", str(self.settings)),
                            ("ADRIA_BT_CLAUDE_JSON", str(self.claude_json))):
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

    def test_fresh_detects_a_configured_folder_again(self):
        self.run_main("setup", ".", "--set", "commit={key} - {summary}")
        _, kept = self.run_main("setup", ".", "--dry-run")
        code, out = self.run_main("setup", ".", "--fresh", "--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("set:\n  repos.", kept)
        self.assertIn("  repos.demo-backend.commit = {key}: {summary}", out.split("kept:")[0])

    def test_help_names_the_fresh_flag(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
            commands.main(["setup", "--help"])
        self.assertIn("--fresh", out.getvalue())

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

    def test_the_hint_for_a_missing_token_is_a_command_that_works_with_nothing_stored(self):
        _, out = self.run_main("status", ".")
        self.assertIn("adria auth email", out)
        self.assertIn("adria auth set jira --from-clipboard --email <your Jira email>", out)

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


class StatusLanguage(CommandCase):
    def project_line(self):
        return next(l for l in self.run_main("status", ".")[1].splitlines() if l.startswith("  sprints:"))

    def test_the_project_line_names_no_language_when_the_project_has_none(self):
        self.fake.my_titles = self.fake.project_titles = []
        config.save_credentials("jira", "me@test", TOKEN)
        self.run_main("setup", ".", "--set", "language=en")
        path = self.home / "projects" / "DEMO.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        cfg.pop("language", None)
        path.write_text(json.dumps(cfg), encoding="utf-8")
        out = self.run_main("status", ".")[1]
        self.assertIn(", language en", out, "the profile line")
        self.assertEqual(self.project_line(), "  sprints: yes")
        cfg["language"] = "fr"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(self.project_line(), "  sprints: yes, language fr")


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


class AuthEmail(CommandCase):
    QUESTION = "email: which email do you sign in to Jira with?\n"
    PLACEHOLDER = '  --email "<EMAIL>"\n'

    def setUp(self):
        super().setUp()
        self.git_email = "dev@example.test"
        patcher = mock.patch.object(FakeGit, "user_email", lambda _: self.git_email)
        patcher.start()
        self.addCleanup(patcher.stop)
        # an invented site, so that no company domain is written here
        patcher = mock.patch.object(config, "site", lambda: {"jira": {"site": "https://demo-co.atlassian.net"}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def claude(self, email, **extra):
        self.claude_json.write_text(json.dumps({"oauthAccount": {"emailAddress": email}, **extra}), encoding="utf-8")

    def candidates(self):
        """The lines between the question and the placeholder, after checking both are where they belong."""
        code, out = self.run_main("auth", "email")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith(self.QUESTION), out)
        self.assertTrue(out.endswith(self.PLACEHOLDER), out)
        return out[len(self.QUESTION):-len(self.PLACEHOLDER)].splitlines()

    def test_the_stored_email_comes_first_then_claude_then_git(self):
        config.save_credentials("jira", "stored@example.test", TOKEN)
        self.claude("login@example.test")
        self.assertEqual(self.candidates(), [
            "  --email stored@example.test    (stored with the current token)",
            "  --email login@example.test    (your Claude account)",
            "  --email dev@example.test    (git user.email)"])

    def test_a_claude_email_on_the_site_domain_goes_ahead_of_git(self):
        self.claude("me@democo.test")  # the site label is demo-co: only letters and digits are compared
        self.assertEqual(self.candidates(), [
            "  --email me@democo.test    (your Claude account, domain matches the Jira site)",
            "  --email dev@example.test    (git user.email)"])

    def test_a_git_email_on_the_site_domain_goes_ahead_of_claude(self):
        self.claude("login@example.test")
        self.git_email = "Dev@Demo-Co.example.test"
        self.assertEqual(self.candidates(), [
            "  --email Dev@Demo-Co.example.test    (git user.email, domain matches the Jira site)",
            "  --email login@example.test    (your Claude account)"])

    def test_a_stored_email_stays_first_when_another_one_matches_the_site(self):
        config.save_credentials("jira", "stored@example.test", TOKEN)
        self.claude("me@democo.test")
        self.assertEqual(self.candidates()[0], "  --email stored@example.test    (stored with the current token)")

    def test_one_address_from_several_sources_appears_once_with_the_higher_ranked_note(self):
        config.save_credentials("jira", "Me@example.test", TOKEN)
        self.claude("me@example.test")
        self.git_email = "ME@EXAMPLE.TEST"
        self.assertEqual(self.candidates(), ["  --email Me@example.test    (stored with the current token)"])
        (self.home / "credentials.json").unlink()
        self.assertEqual(self.candidates(), ["  --email me@example.test    (your Claude account)"])

    def test_no_source_still_asks_and_shows_the_placeholder(self):
        self.git_email = None
        self.assertEqual(self.candidates(), [])

    def test_an_unusable_claude_file_is_no_candidate_and_no_error(self):
        self.git_email = None
        for content in (b"{broken", b"\xff\xfe\x00", b"[]", b"null", b"{}", b'{"oauthAccount": null}',
                        b'{"oauthAccount": "x@example.test"}', b'{"oauthAccount": {}}',
                        b'{"oauthAccount": {"emailAddress": 7}}', b"[" * 100000):
            self.claude_json.write_bytes(content)
            self.assertEqual(self.candidates(), [], content[:40])
        self.claude_json.unlink()
        self.claude_json.mkdir()  # there, but not readable as a file
        self.assertEqual(self.candidates(), [])

    def test_nothing_but_the_email_leaves_a_claude_file_that_holds_secrets(self):
        self.git_email = None
        secrets = {"mcpServers": {"atlassian": {"env": {"JIRA_USERNAME": "other@example.test",
                                                        "JIRA_API_TOKEN": TOKEN}}}}
        self.claude_json.write_text(json.dumps({"oauthAccount": {"emailAddress": "login@example.test",
                                                                 "organizationName": "private-org"}, **secrets}),
                                    encoding="utf-8")
        code, out = self.run_main("auth", "email")
        self.assertEqual(out, self.QUESTION + "  --email login@example.test    (your Claude account)\n"
                         + self.PLACEHOLDER)

    def test_a_value_that_is_not_one_plain_address_is_never_printed(self):
        # the lines are commands a skill may run: nothing that a shell would read as more than an address
        self.git_email = None
        for value in (TOKEN, "a@example.test; echo x", "a@example.test\n  --email b@example.test",
                      "$(id)@example.test", "`id`@example.test", '"a"@example.test', "a@@example.test", "@", ""):
            self.claude(value)
            self.assertEqual(self.candidates(), [], value)

    def test_an_apostrophe_is_quoted(self):
        self.git_email = "o'neil@example.test"
        self.assertEqual(self.candidates(), ['  --email "o\'neil@example.test"    (git user.email)'])

    def test_an_unreadable_credentials_file_is_no_candidate_and_no_error(self):
        self.home.mkdir()
        for content in ("{broken", "[]", '{"jira": "x"}'):
            (self.home / "credentials.json").write_text(content, encoding="utf-8")
            self.assertEqual(self.candidates(), ["  --email dev@example.test    (git user.email)"], content)

    def test_sends_no_request_and_writes_no_file(self):
        config.save_credentials("jira", "stored@example.test", TOKEN)
        self.claude("login@example.test")

        def files():
            return {p: p.read_bytes() for p in Path(self.tmp.name).rglob("*") if p.is_file()}
        before = files()
        self.candidates()
        self.assertEqual(files(), before)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.dry_flags, [], "no connection is even built")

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

    def test_without_email_the_stored_one_is_used(self):
        config.save_credentials("jira", "stored@example.test", "old")
        code, out = self.run_auth(FakeClipboard())
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["jira"], {"email": "stored@example.test", "token": TOKEN})

    def test_without_email_and_nothing_stored_the_git_email_is_not_guessed(self):
        class Untouchable:
            def read(self):
                raise AssertionError("the clipboard was read")

            def clear(self):
                raise AssertionError("the clipboard was cleared")

        code, out = self.run_auth(Untouchable())  # FakeGit has a user.email
        self.assertEqual(code, 3)
        self.assertEqual(out, "error: no email for the Jira account: pass --email (adria auth email lists candidates)\n")
        self.assertFalse((self.home / "credentials.json").exists())
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.fake.calls, [])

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


class TokenCheckFailures(CommandCase):
    """Only a 401 or 403 says anything about the token or the email; the rest is Jira not answering properly."""

    def answer_with(self, answer):
        def intercept(method, path, body):
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.fake.intercept = intercept

    def from_clipboard(self):
        self.clipboard = FakeClipboard()
        with mock.patch.object(S, "Clipboard", lambda: self.clipboard), \
                mock.patch.object(commands, "Client", lambda base, e, t: self.fake.client()):
            return self.run_main("auth", "set", "jira", "--from-clipboard", "--email", "me@example.test")

    def prompted(self):
        with mock.patch.object(commands.getpass, "getpass", lambda _: TOKEN), \
                mock.patch.object(commands, "Client", lambda base, e, t: self.fake.client()):
            return self.run_main("auth", "set", "jira", "--email", "me@example.test")

    def check(self, answer, expected_from_clipboard, expected_prompted):
        self.answer_with(answer)
        for path, expected in ((self.from_clipboard, expected_from_clipboard), (self.prompted, expected_prompted)):
            with self.subTest(path=path.__name__, answer=answer):
                code, out = path()
                self.assertEqual((code, out), (3, f"error: {expected}\n"))
                self.assertNotIn(TOKEN, out)
                self.assertFalse((self.home / "credentials.json").exists())
                self.assertFalse(self.settings.exists())
        self.assertTrue(self.clipboard.cleared, "a token that was read is never left on the clipboard")

    def test_a_401_names_the_two_things_to_check(self):
        hint = ('check that the email is the one you sign in to Jira with and that the token was made with '
                '"Create API token", not "with scopes"')
        said = f"Jira refused the token (HTTP 401): {hint}; then "
        self.check((401, b'{"message": "no"}'), said + "copy it again and retry", said + "check it and retry")

    def test_a_403_says_the_token_was_refused(self):
        self.check((403, b'{"message": "no"}'), "Jira refused the token (HTTP 403); copy it again and retry",
                   "Jira refused the token (HTTP 403); check it and retry")

    def test_any_other_status_does_not_blame_the_token(self):
        for status in (404, 429, 500, 503):
            said = f"Jira could not be reached or answered with an error (HTTP {status}); the token was not stored, "
            self.check((status, f"echo {TOKEN}".encode()),
                       said + "copy it again and retry later", said + "retry later")

    def test_no_answer_does_not_blame_the_token(self):
        said = "Jira could not be reached or answered with an error; the token was not stored, "
        self.check(OSError("timed out"), said + "copy it again and retry later", said + "retry later")

    def test_an_unusable_answer_does_not_blame_the_token_and_stores_nothing(self):
        said = "Jira could not be reached or answered with an error (HTTP 200); the token was not stored, "
        self.check((200, b"<html>maintenance</html>"), said + "copy it again and retry later", said + "retry later")
        said = "Jira could not be reached or answered with an error; the token was not stored, "
        for body in (b"{}", b"[]", b""):
            self.check((200, body), said + "copy it again and retry later", said + "retry later")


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
