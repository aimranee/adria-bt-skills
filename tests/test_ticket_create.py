"""`adria ticket create` through main(): what is printed and which exit code, for refusals, partial writes and dry runs."""
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import commands, config
from adria_bt.jira import Jira

from .fake_jira import PROJECT, FakeJira
from .test_jira import nth, plan, ticket


class TicketCreateCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ADRIA_BT_HOME"] = str(Path(self.tmp.name) / "home")
        self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")
        config.write_json(config.home() / "projects" / "DEMO.json", copy.deepcopy(PROJECT))
        self.fake = FakeJira()
        patcher = mock.patch.object(commands, "_jira", lambda dry_run=False: Jira(self.fake.client(), dry_run=dry_run))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_create(self, the_plan, *flags):
        path = Path(self.tmp.name) / "plan.json"
        path.write_text(json.dumps(the_plan), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["ticket", "create", str(path), *flags])
        return code, out.getvalue()

    def test_a_dry_run_prints_the_sprint_by_name_first_and_writes_nothing(self):
        code, out = self.run_create(plan(ticket("ui", ["api"]), ticket("api")), "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "sprint: Sprint 7 (7)")
        self.assertIn("dry run OK", out)
        self.assertEqual(self.fake.writes, [])

    def test_a_real_run_prints_the_sprint_before_the_created_lines(self):
        code, out = self.run_create(plan(ticket("a")))
        lines = out.splitlines()
        self.assertEqual((code, lines[0]), (0, "sprint: Sprint 7 (7)"))
        self.assertTrue(lines[1].startswith("created DEMO-100: "))
        self.assertEqual(lines[-1], "created: DEMO-100")

    def test_a_refused_plan_still_exits_2_and_says_nothing_was_written(self):
        code, out = self.run_create(plan())
        self.assertEqual(code, 2)
        self.assertIn("REFUSED, nothing written", out)

    def test_a_ticket_refused_with_a_4xx_after_a_created_one_exits_4_without_an_unknown_line(self):
        self.fake.creates_allowed = 1
        code, out = self.run_create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertIn("PARTIAL, some changes were written:", out)
        self.assertIn("  DEMO-100: Demo-App: Do a", out)
        self.assertIn("HTTP 400", out)
        self.assertNotIn("outcome unknown", out)
        for text in ("REFUSED", "nothing written", "error:"):
            self.assertNotIn(text, out)

    def test_a_ticket_answered_with_a_5xx_after_a_created_one_exits_4_with_an_unknown_line(self):
        self.fake.creates_allowed, self.fake.fail_status = 1, 502
        code, out = self.run_create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertIn("  DEMO-100: Demo-App: Do a", out)
        self.assertIn("  sent, outcome unknown: Demo-App: Do b", out)
        self.assertIn("HTTP 502", out)

    def test_a_link_refused_with_a_4xx_exits_4_and_lists_tickets_only(self):
        self.fake.links_fail = True
        code, out = self.run_create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("DEMO-100: Demo-App: Do api", out)
        self.assertIn("DEMO-101: Demo-App: Do ui", out)
        self.assertNotIn("outcome unknown", out)
        self.assertNotIn("REFUSED", out)

    def test_a_link_answered_with_a_5xx_exits_4_with_an_unknown_line(self):
        self.fake.links_fail, self.fake.fail_status = True, 504
        code, out = self.run_create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: link: DEMO-100 blocks DEMO-101", out)

    def test_a_missing_link_afterwards_exits_4_and_lists_tickets_and_links(self):
        self.fake.links_dropped = True
        code, out = self.run_create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("DEMO-100: Demo-App: Do api", out)
        self.assertIn("link: DEMO-100 blocks DEMO-101", out)
        self.assertIn("not shown as blocked by", out)
        self.assertNotIn("REFUSED", out)

    def test_a_4xx_on_the_first_write_is_a_plain_error_exit_3(self):
        self.fake.creates_allowed = 0
        code, out = self.run_create(plan(ticket("a")))
        self.assertEqual(code, 3)
        self.assertNotIn("PARTIAL", out)

    def test_a_5xx_on_the_first_write_is_unknown_exit_4(self):
        self.fake.creates_allowed, self.fake.fail_status = 0, 504
        code, out = self.run_create(plan(ticket("a")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: Demo-App: Do a", out)
        self.assertNotIn("error:", out)

    # ---- the exact reports ----

    def test_a_create_with_an_unknown_outcome_reports_it_and_exits_4(self):
        self.fake.intercept = nth("/rest/api/3/issue", 1, OSError("timed out"))
        code, out = self.run_create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines()[1:], [
            "created DEMO-100: Demo-App: Do a",
            "PARTIAL, some changes were written:",
            "  DEMO-100: Demo-App: Do a",
            "  sent, outcome unknown: Demo-App: Do b",
            "then it failed: POST /rest/api/3/issue -> no answer: timed out"])

    def test_a_create_answered_with_an_error_after_one_was_made_reports_only_that_one(self):
        self.fake.intercept = nth("/rest/api/3/issue", 1, (400, b"bad"))
        code, out = self.run_create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines()[2:], [
            "PARTIAL, some changes were written:",
            "  DEMO-100: Demo-App: Do a",
            "then it failed: POST /rest/api/3/issue -> HTTP 400: bad"])

    def test_a_create_answered_with_an_error_and_nothing_else_written_is_a_plain_error(self):
        self.fake.intercept = nth("/rest/api/3/issue", 0, (400, b"bad"))
        code, out = self.run_create(plan(ticket("a")))
        self.assertEqual(code, 3)
        self.assertTrue(out.splitlines()[-1].startswith("error: POST /rest/api/3/issue -> HTTP 400"))
        self.assertNotIn("PARTIAL", out)

    def test_a_create_with_no_answer_at_all_is_unknown_not_nothing_written(self):
        self.fake.intercept = nth("/rest/api/3/issue", 0, OSError("timed out"))
        code, out = self.run_create(plan(ticket("a")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: Demo-App: Do a", out)
        self.assertNotIn("nothing written", out)
        self.assertNotIn("error:", out)

    # ---- ticket move ----

    def run_move(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["ticket", "move", *argv])
        return code, out.getvalue()

    def test_a_move_that_did_not_take_is_partial_with_exit_4(self):
        self.fake.keep_transitions = True
        code, out = self.run_move("DEMO-5", "doing")
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines(), [
            "PARTIAL, some changes were written:",
            "  transition to In Progress sent for DEMO-5",
            "then it failed: DEMO-5 is in 'To Do' after the move, expected 'In Progress'"])

    def test_a_move_with_no_answer_is_unknown_with_exit_4(self):
        self.fake.intercept = nth("/transitions", 0, OSError("timed out"))
        code, out = self.run_move("DEMO-5", "doing")
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines(), [
            "PARTIAL, some changes were written:",
            "  sent, outcome unknown: transition to In Progress for DEMO-5",
            "then it failed: POST /rest/api/3/issue/DEMO-5/transitions -> no answer: timed out"])

    def test_a_move_answered_with_a_5xx_is_unknown_with_exit_4(self):
        self.fake.intercept = nth("/transitions", 0, (502, b"bad gateway"))
        code, out = self.run_move("DEMO-5", "doing")
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: transition to In Progress for DEMO-5", out)

    def test_a_move_answered_with_a_4xx_is_a_plain_error_with_exit_3(self):
        self.fake.intercept = nth("/transitions", 0, (400, b"no"))
        code, out = self.run_move("DEMO-5", "doing")
        self.assertEqual(code, 3)
        self.assertEqual(out.strip(), "error: POST /rest/api/3/issue/DEMO-5/transitions -> HTTP 400: no")

    def test_a_refused_move_is_still_exit_2(self):
        code, out = self.run_move("DEMO-5", "done")
        self.assertEqual(code, 2)
        self.assertIn("REFUSED, nothing written", out)

    # ---- malformed plans and keys ----

    def test_a_malformed_plan_file_is_refused_with_exit_2_not_a_traceback(self):
        for bad in ([], "plan", 3, None, {"module": ["x"], "tickets": []}, {"module": "Demo-App", "tickets": "t"},
                    plan(ticket("a", ["t1"]) | {"blockedBy": "t1"})):
            code, out = self.run_create(bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("REFUSED, nothing written", out)
        self.assertEqual(self.fake.writes, [])

    def test_a_key_must_match_the_pattern_exactly_before_any_request(self):
        seen = []
        self.fake.intercept = lambda *a: seen.append(a)
        for argv in (["ticket", "get", "demo-5"], ["ticket", "get", "DEMO-5\n"], ["ticket", "get", "DEMO-5 "],
                     ["ticket", "get", "../x"], ["ticket", "get", "DEMO"], ["ticket", "move", "DEMO-5\n", "doing"],
                     ["ticket", "move", "DEMO-5;x", "doing"]):
            err = io.StringIO()
            with self.assertRaises(SystemExit, msg=argv) as ctx, contextlib.redirect_stderr(err):
                commands.main(argv)
            self.assertEqual(ctx.exception.code, 1, argv)
            self.assertIn("ticket key", err.getvalue())
        self.assertEqual((seen, self.fake.calls), ([], []))

    def test_a_valid_key_still_works(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(commands.main(["ticket", "get", "DEMO-5"]), 0)

    # ---- the token ----

    def test_a_rejected_stored_token_says_how_to_renew_it(self):
        self.fake.reject_token = True
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["whoami"])
        self.assertEqual(code, 3)
        text = out.getvalue()
        self.assertTrue(text.startswith("error: Jira rejected the stored token (HTTP 401)"), text)
        self.assertIn("adria auth open jira", text)
        self.assertIn("adria auth set jira --from-clipboard", text)

    def test_other_http_errors_are_not_reported_as_a_rejected_token(self):
        self.fake.intercept = nth("/myself", 0, (403, b"no"), method="GET")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["whoami"])
        self.assertEqual(code, 3)
        self.assertNotIn("rejected", out.getvalue())

    def test_without_a_terminal_the_token_prompt_points_to_the_clipboard(self):
        def run(**patches):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(commands.getpass, "getpass", side_effect=EOFError), \
                    mock.patch("builtins.input", side_effect=EOFError):
                return commands.main(["auth", "set", "jira", *patches.get("argv", [])]), out.getvalue()
        for argv in ([], ["--email", "me@test"]):
            code, out = run(argv=argv)
            self.assertEqual(code, 3, argv)
            self.assertIn("--from-clipboard", out)
            self.assertNotIn("Traceback", out)

    def test_a_token_typed_at_the_prompt_that_jira_refuses_is_not_called_a_stored_token(self):
        self.fake.reject_token = True
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(commands.getpass, "getpass", lambda _: "tok"), \
                mock.patch.object(commands, "Client", lambda base, e, t: self.fake.client()):
            code = commands.main(["auth", "set", "jira", "--email", "me@test"])
        self.assertEqual(code, 3)
        self.assertNotIn("stored token", out.getvalue())
        self.assertIn("refused", out.getvalue())
        self.assertFalse((config.home() / "credentials.json").exists())


if __name__ == "__main__":
    unittest.main()
