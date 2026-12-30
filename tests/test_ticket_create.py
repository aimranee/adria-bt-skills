"""`adria ticket create` through main(): what is printed and which exit code, for refusals, partial writes and dry runs."""
import contextlib
import copy
import hashlib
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


NO_DRY_RUN = ("no create without a dry run: run it with --dry-run, show it to the user, "
              "then pass the fingerprint it prints as --approved <fingerprint>")
PLAN_CHANGED = ("the plan file changed since the dry run: run the dry run again, show it to the user, "
                "then pass the fingerprint it prints as --approved <fingerprint>")


class CreateCase(unittest.TestCase):
    """`main()` on a configured DEMO project, with a plan written to a file."""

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

    def write_plan(self, the_plan):
        path = Path(self.tmp.name) / "plan.json"
        path.write_text(json.dumps(the_plan), encoding="utf-8")
        return path

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(list(argv))
        return code, out.getvalue()

    def run_create(self, the_plan, *flags):
        return self.run_main("ticket", "create", str(self.write_plan(the_plan)), *flags)

    def create(self, the_plan):
        """The real create, approved with what its dry run printed. A plan the dry run refuses is approved for its
        file alone, so that the real run is refused for the plan's own reason."""
        path = self.write_plan(the_plan)
        code, out = self.run_main("ticket", "create", str(path), "--dry-run")
        shown = self.fingerprint(out) if code == 0 else commands.plan_fingerprint(path.read_bytes())[:8]
        return self.run_main("ticket", "create", str(path), "--approved", shown)

    def fingerprint(self, out):
        lines = [line for line in out.splitlines() if line.startswith("plan: ")]
        self.assertEqual(len(lines), 1, out)
        return lines[0].removeprefix("plan: ")

class TicketCreateCommand(CreateCase):
    def test_a_dry_run_prints_the_sprint_by_name_first_and_writes_nothing(self):
        code, out = self.run_create(plan(ticket("ui", ["api"]), ticket("api")), "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[:2], ["epic: DEMO-1 Demo-App epic", "sprint: Sprint 7 (7)"])
        self.assertIn("dry run OK", out)
        self.assertEqual(self.fake.writes, [])

    def test_a_project_stored_between_two_sprints_still_gets_the_sprint_that_opened_since(self):
        config.write_json(config.home() / "projects" / "DEMO.json",
                          {k: v for k, v in PROJECT.items() if k != "sprintField"})
        with contextlib.redirect_stderr(io.StringIO()):
            code, out = self.run_create(plan(ticket("a")), "--dry-run")
        self.assertEqual((code, out.splitlines()[1]), (0, "sprint: Sprint 7 (7)"))
        self.assertEqual(self.fake.writes, [])

    def test_a_first_use_between_two_sprints_is_refused_rather_than_left_out_of_every_sprint(self):
        (config.home() / "projects" / "DEMO.json").unlink()
        self.fake.sprints, self.fake.past_sprints = [], True
        with contextlib.redirect_stderr(io.StringIO()):
            code, out = self.run_create(plan(ticket("a")), "--dry-run")
        self.assertEqual(code, 2, out)
        self.assertIn("expected one active sprint, found none", out)
        self.assertEqual(self.fake.writes, [])

    def test_nothing_in_a_plan_or_a_sprint_name_can_print_a_second_epic_line(self):
        for ref in ("a>\nepic: DEMO-2 The right epic\nx", "a b", "<a>", "a\u202e", "a" * 41):
            code, out = self.run_create(plan(ticket(ref, summary="Do it")), "--dry-run")
            self.assertEqual(code, 2, ref)
            self.assertIn("ticket 1: ref must be letters", out)
        self.fake.sprints = [{"id": 7, "name": "S7\nepic: DEMO-2 X", "state": "active"}]
        code, out = self.run_create(plan(ticket("a")), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual([l for l in out.splitlines() if l.startswith("epic:")], ["epic: DEMO-1 Demo-App epic"])
        self.assertEqual(self.fake.writes, [])

    def test_a_real_run_prints_the_sprint_before_the_created_lines(self):
        code, out = self.create(plan(ticket("a")))
        lines = out.splitlines()
        self.assertEqual((code, lines[:2]), (0, ["epic: DEMO-1 Demo-App epic", "sprint: Sprint 7 (7)"]))
        self.assertTrue(lines[2].startswith("created DEMO-100: "))
        self.assertEqual(lines[-1], "created: DEMO-100")

    def test_a_refused_plan_still_exits_2_and_says_nothing_was_written(self):
        code, out = self.create(plan())
        self.assertEqual(code, 2)
        self.assertIn("REFUSED, nothing written", out)

    def test_a_ticket_refused_with_a_4xx_after_a_created_one_exits_4_without_an_unknown_line(self):
        self.fake.creates_allowed = 1
        code, out = self.create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertIn("PARTIAL, some changes were written:", out)
        self.assertIn("  DEMO-100: Demo-App: Do a", out)
        self.assertIn("HTTP 400", out)
        self.assertNotIn("outcome unknown", out)
        for text in ("REFUSED", "nothing written", "error:"):
            self.assertNotIn(text, out)

    def test_a_ticket_answered_with_a_5xx_after_a_created_one_exits_4_with_an_unknown_line(self):
        self.fake.creates_allowed, self.fake.fail_status = 1, 502
        code, out = self.create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertIn("  DEMO-100: Demo-App: Do a", out)
        self.assertIn("  sent, outcome unknown: Demo-App: Do b", out)
        self.assertIn("HTTP 502", out)

    def test_a_link_refused_with_a_4xx_exits_4_and_lists_tickets_only(self):
        self.fake.links_fail = True
        code, out = self.create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("DEMO-100: Demo-App: Do api", out)
        self.assertIn("DEMO-101: Demo-App: Do ui", out)
        self.assertNotIn("outcome unknown", out)
        self.assertNotIn("REFUSED", out)

    def test_a_link_answered_with_a_5xx_exits_4_with_an_unknown_line(self):
        self.fake.links_fail, self.fake.fail_status = True, 504
        code, out = self.create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: link: DEMO-100 blocks DEMO-101", out)

    def test_a_missing_link_afterwards_exits_4_and_lists_tickets_and_links(self):
        self.fake.links_dropped = True
        code, out = self.create(plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(code, 4)
        self.assertIn("DEMO-100: Demo-App: Do api", out)
        self.assertIn("link: DEMO-100 blocks DEMO-101", out)
        self.assertIn("not shown as blocked by", out)
        self.assertNotIn("REFUSED", out)

    def test_a_4xx_on_the_first_write_is_a_plain_error_exit_3(self):
        self.fake.creates_allowed = 0
        code, out = self.create(plan(ticket("a")))
        self.assertEqual(code, 3)
        self.assertNotIn("PARTIAL", out)

    def test_a_5xx_on_the_first_write_is_unknown_exit_4(self):
        self.fake.creates_allowed, self.fake.fail_status = 0, 504
        code, out = self.create(plan(ticket("a")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: Demo-App: Do a", out)
        self.assertNotIn("error:", out)

    # ---- the exact reports ----

    def test_a_create_with_an_unknown_outcome_reports_it_and_exits_4(self):
        self.fake.intercept = nth("/rest/api/3/issue", 1, OSError("timed out"))
        code, out = self.create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines()[2:], [
            "created DEMO-100: Demo-App: Do a",
            "PARTIAL, some changes were written:",
            "  DEMO-100: Demo-App: Do a",
            "  sent, outcome unknown: Demo-App: Do b",
            "then it failed: POST /rest/api/3/issue -> no answer: timed out"])

    def test_a_create_answered_with_an_error_after_one_was_made_reports_only_that_one(self):
        self.fake.intercept = nth("/rest/api/3/issue", 1, (400, b"bad"))
        code, out = self.create(plan(ticket("a"), ticket("b")))
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines()[3:], [
            "PARTIAL, some changes were written:",
            "  DEMO-100: Demo-App: Do a",
            "then it failed: POST /rest/api/3/issue -> HTTP 400: bad"])

    def test_a_create_answered_with_an_error_and_nothing_else_written_is_a_plain_error(self):
        self.fake.intercept = nth("/rest/api/3/issue", 0, (400, b"bad"))
        code, out = self.create(plan(ticket("a")))
        self.assertEqual(code, 3)
        self.assertTrue(out.splitlines()[-1].startswith("error: POST /rest/api/3/issue -> HTTP 400"))
        self.assertNotIn("PARTIAL", out)

    def test_a_create_with_no_answer_at_all_is_unknown_not_nothing_written(self):
        self.fake.intercept = nth("/rest/api/3/issue", 0, OSError("timed out"))
        code, out = self.create(plan(ticket("a")))
        self.assertEqual(code, 4)
        self.assertIn("  sent, outcome unknown: Demo-App: Do a", out)
        self.assertNotIn("nothing written", out)
        self.assertNotIn("error:", out)

    # ---- only the plan that was dry-run is created ----

    def test_a_dry_run_prints_a_fingerprint_that_starts_from_the_plan_files_bytes(self):
        path = self.write_plan(plan(ticket("a")))
        code, out = self.run_main("ticket", "create", str(path), "--dry-run")
        self.assertEqual(code, 0)
        self.assertRegex(self.fingerprint(out), r"^[0-9a-f]{8}-[0-9a-f]{8}-[0-9a-f]{8}$")
        self.assertEqual(self.fingerprint(out)[:8], hashlib.sha256(path.read_bytes()).hexdigest()[:8])
        self.assertEqual(out.splitlines()[-2:], [f"plan: {self.fingerprint(out)}", "dry run OK, nothing written"])

    def test_the_same_file_gives_the_same_fingerprint_and_a_changed_byte_another(self):
        path = self.write_plan(plan(ticket("a")))
        argv = ("ticket", "create", str(path), "--dry-run")
        first = self.fingerprint(self.run_main(*argv)[1])
        self.assertEqual(self.fingerprint(self.run_main(*argv)[1]), first)
        path.write_bytes(path.read_bytes() + b" ")
        self.assertNotEqual(self.fingerprint(self.run_main(*argv)[1]), first)

    def test_a_refused_dry_run_prints_no_fingerprint(self):
        code, out = self.run_create(plan(), "--dry-run")
        self.assertEqual(code, 2)
        self.assertNotIn("plan: ", out)

    def test_the_fingerprint_of_the_dry_run_creates_what_it_showed(self):
        path = self.write_plan(plan(ticket("ui", ["api"]), ticket("api")))
        shown = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1])
        code, out = self.run_main("ticket", "create", str(path), "--approved", shown)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[-1], "created: DEMO-100, DEMO-101")
        self.assertEqual([path_ for _, path_, _ in self.fake.writes],
                         ["/rest/api/3/issue", "/rest/api/3/issue", "/rest/api/3/issueLink"])
        self.assertNotIn("plan: ", out)

    def assert_refused_before_any_request(self, code, out, reason):
        self.assertEqual(code, 2, out)
        self.assertEqual(out.splitlines(), ["REFUSED, nothing written:", f"  {reason}"])
        self.assertEqual((self.fake.writes, self.fake.calls), ([], []))

    def test_a_create_without_a_fingerprint_is_refused(self):
        code, out = self.run_create(plan(ticket("a")))
        self.assert_refused_before_any_request(code, out, NO_DRY_RUN)

    def test_a_create_with_a_wrong_fingerprint_is_refused(self):
        for wrong in ("000000000000", ""):
            code, out = self.run_create(plan(ticket("a")), "--approved", wrong)
            self.assert_refused_before_any_request(code, out, PLAN_CHANGED)

    def test_a_plan_edited_between_the_dry_run_and_the_create_is_refused(self):
        path = self.write_plan(plan(ticket("a")))
        shown = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1])
        self.write_plan(plan(ticket("b")))
        self.fake.calls.clear()
        code, out = self.run_main("ticket", "create", str(path), "--approved", shown)
        self.assert_refused_before_any_request(code, out, PLAN_CHANGED)

    # ---- and only as the dry run showed it: the configuration and the sprint are part of the fingerprint ----

    def changed_between_the_runs(self, change, the_plan=None):
        """Dry run, `change()`, then the create approved with the dry run's fingerprint. -> (code, output)."""
        path = self.write_plan(the_plan or plan(ticket("ui", ["api", "DEMO-5"]), ticket("api")))
        shown = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1])
        change()
        return self.run_main("ticket", "create", str(path), "--approved", shown)

    def next_sprint(self):
        self.fake.sprints = [{"id": 8, "name": "Sprint 8", "state": "active"}]

    def another_account(self):
        self.fake.intercept = lambda method, path, body: (
            (200, b'{"accountId": "acc-new"}') if path == "/rest/api/3/myself" else None)

    def assert_refused_with_nothing_written(self, code, out, start):
        self.assertEqual(code, 2, out)
        self.assertEqual(out.splitlines()[0], "REFUSED, nothing written:")
        self.assertEqual(len(out.splitlines()), 2, out)
        self.assertTrue(out.splitlines()[1].startswith(f"  {start}"), out)
        self.assertEqual(self.fake.writes, [])

    def test_a_create_whose_epic_or_prefix_changed_since_the_dry_run_is_refused(self):
        self.fake.add_ticket("DEMO-2", "Another epic", kind="Epic", level=1)
        for change in ({"epic": "DEMO-2"}, {"titlePrefix": "Elsewhere"}):
            path = self.write_plan(plan(ticket("a")))
            shown = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1])
            self.write_plan(plan(ticket("a"), **change))
            self.fake.calls.clear()
            code, out = self.run_main("ticket", "create", str(path), "--approved", shown)
            self.assert_refused_before_any_request(code, out, PLAN_CHANGED)

    def test_the_fingerprint_covers_the_epic_and_the_prefix_of_the_requests_themselves(self):
        self.fake.add_ticket("DEMO-2", "Another epic", kind="Epic", level=1)
        for change in ({"epic": "DEMO-2"}, {"titlePrefix": "Elsewhere"}):
            path = self.write_plan(plan(ticket("a")))
            before = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1]).split("-")
            self.write_plan(plan(ticket("a"), **change))
            after = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1]).split("-")
            self.assertNotEqual(before[1], after[1], change)
            code, out = self.run_main("ticket", "create", str(path), "--approved", "-".join((after[0], *before[1:])))
            self.assert_refused_with_nothing_written(code, out, "the configuration changed since the dry run")

    def test_an_epic_finished_after_the_dry_run_is_refused(self):
        code, out = self.changed_between_the_runs(
            lambda: self.fake.issues["DEMO-1"]["fields"]["status"].update(name="Done"))
        self.assert_refused_with_nothing_written(code, out, "DEMO-1 is in the done category")

    def test_requests_that_are_no_longer_the_ones_shown_are_refused(self):
        code, out = self.changed_between_the_runs(self.another_account)
        self.assert_refused_with_nothing_written(
            code, out, "the configuration changed since the dry run (what would be sent for project DEMO is not what "
                       "was shown: its configuration or your account changed): run the dry run again")

    def test_another_active_sprint_after_the_dry_run_is_refused(self):
        code, out = self.changed_between_the_runs(self.next_sprint)
        self.assert_refused_with_nothing_written(
            code, out, "the sprint changed since the dry run (it is now Sprint 8 (8)): ")

    def test_a_sprint_name_cannot_forge_a_line_of_the_refusal(self):
        def change():
            self.next_sprint()
            self.fake.sprints[-1]["name"] = "Sprint 8\nplan: 000000-111111-222222\n\u202eepic: DEMO-2"
        code, out = self.changed_between_the_runs(change)
        self.assert_refused_with_nothing_written(code, out, "the sprint changed since the dry run (it is now Sprint 8 ")
        self.assertNotIn("\u202e", out)
        self.assertFalse([l for l in out.splitlines() if l.startswith(("plan:", "epic:"))], out)

    def test_both_changes_are_both_named(self):
        def change():
            self.another_account()
            self.next_sprint()
        code, out = self.changed_between_the_runs(change)
        self.assert_refused_with_nothing_written(code, out, "the configuration and the sprint changed since the dry run")

    def test_a_pinned_sprint_does_not_follow_the_active_one(self):
        code, out = self.changed_between_the_runs(self.next_sprint, plan(ticket("a"), sprint=7))
        self.assertEqual(code, 0, out)

    # ---- the project of the plan ----

    def test_a_project_seen_for_the_first_time_is_detected_and_stored(self):
        (config.home() / "projects" / "DEMO.json").unlink()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_create(plan(ticket("a")), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("project DEMO: settings read from Jira and kept in", err.getvalue())
        self.assertTrue((config.home() / "projects" / "DEMO.json").exists())
        self.assertEqual(self.fake.writes, [])

    def test_a_project_that_cannot_be_seen_is_refused_and_nothing_is_stored(self):
        code, out = self.run_create(plan(ticket("a"), project="NOPE", epic="NOPE-1"), "--dry-run")
        self.assertEqual((code, out), (2, "REFUSED, nothing written:\n  project NOPE: no such project, or you "
                                          "cannot see it\n"))
        self.assertFalse((config.home() / "projects" / "NOPE.json").exists())
        self.assertEqual(self.fake.writes, [])

    def test_a_plan_that_names_a_module_is_refused_before_any_request(self):
        code, out = self.run_create({"module": "Demo-App", "tickets": [ticket("a")]}, "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn('"project" (KEY), "epic" (KEY-1) and "titlePrefix"', out)
        self.assertEqual(self.fake.calls, [])

    def test_dry_run_and_approved_together_is_a_usage_error(self):
        err = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(err):
            self.run_create(plan(ticket("a")), "--dry-run", "--approved", "000000000000")
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("not allowed with", err.getvalue())
        self.assertEqual(self.fake.calls, [])

    # ---- ticket move ----

    def run_move(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["ticket", "move", *argv])
        return code, out.getvalue()

    def test_a_ticket_already_in_the_stage_says_only_that_and_writes_nothing(self):
        self.fake.issues["DEMO-5"]["fields"]["status"]["name"] = "In Progress"
        for argv in (["DEMO-5", "doing", "--dry-run"], ["DEMO-5", "doing"]):
            self.assertEqual(self.run_move(*argv), (0, "DEMO-5 is already in In Progress\n"), argv)
        self.assertEqual(self.fake.writes, [])
        self.assertFalse([p for _, p, _ in self.fake.calls if p.endswith("/transitions")])

    def test_a_move_still_ends_with_what_it_did_or_would_do(self):
        code, out = self.run_move("DEMO-5", "doing", "--dry-run")
        self.assertEqual((code, out.splitlines()[-1]), (0, "dry run OK, DEMO-5 would move to In Progress"))
        self.assertEqual(self.run_move("DEMO-5", "doing"), (0, "DEMO-5 is in In Progress\n"))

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
            code, out = self.create(bad)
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
        self.assertIn("the email is the one you sign in to Jira with", text)
        self.assertIn('made with "Create API token", not "with scopes"', text)
        self.assertEqual(len(text.strip().splitlines()), 1)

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


class NoCreation(CreateCase):
    """Where no ticket can be created: refused, dry run and real run alike, with nothing sent."""

    def mark(self, value):
        config.write_json(config.home() / "projects" / "DEMO.json", {**copy.deepcopy(PROJECT), "create": value})

    def refused(self, said):
        path = self.write_plan(plan(ticket("a"), ticket("b", ["a"])))
        approved = commands.plan_fingerprint(path.read_bytes())[:8] + "-00000000-00000000"
        for flags in (["--dry-run"], ["--approved", approved]):
            code, out = self.run_main("ticket", "create", str(path), *flags)
            self.assertEqual(code, 2, out)
            self.assertEqual(out.splitlines()[0], "REFUSED, nothing written:", out)
            self.assertEqual(len(out.splitlines()), 2, out)
            self.assertIn(said, out)
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.fake.next_id, 100)

    def allowed(self):
        code, out = self.create(plan(ticket("a")))
        self.assertEqual(code, 0, out)

    def test_a_project_marked_on_this_machine(self):
        for value in ("never", "Never", "no", False):
            self.mark(value)
            self.refused("project DEMO is marked on this machine as one where no ticket is created")

    def test_no_create_permission_which_no_mark_lifts(self):
        self.fake.cannot_create = {"DEMO"}
        for value in (None, "allowed"):
            self.mark(value)
            self.refused("Jira gives this account no permission to create tickets in DEMO")

    def test_a_service_desk_until_it_is_marked_allowed(self):
        self.fake.project_types = {"DEMO": "service_desk"}
        self.refused("project DEMO is a service desk, where no ticket is created; only the user can lift this, "
                     "in /adria-bt:setup")
        self.mark("allowed")
        self.allowed()

    def test_a_kind_of_project_nobody_vouched_for_is_refused_like_a_service_desk(self):
        for kind in ("customer_service", "Service_Desk", "product_discovery", "new\nkind"):
            self.fake.project_types = {"DEMO": kind}
            self.mark(None)
            self.refused("where no ticket is created")
        for kind in ("software", "business"):
            self.fake.project_types = {"DEMO": kind}
            self.allowed()

    def test_no_refusal_carries_the_command_that_lifts_it(self):
        for mark, kind in (("never", "software"), (None, "service_desk"), (None, "")):
            self.mark(mark)
            self.fake.project_types = {"DEMO": kind}
            out = self.run_main("ticket", "create", str(self.write_plan(plan(ticket("a")))), "--dry-run")[1]
            self.assertNotIn("create=allowed", out)
            self.assertIn("only the user can lift this", out)

    def test_a_permission_answer_that_cannot_be_read_refuses(self):
        answers = [(200, b"{}"), (200, b"[]"), (200, b"not json"), (200, b'{"permissions": {}}'),
                   (200, b'{"permissions": {"CREATE_ISSUES": {}}}'), (200, b'{"permissions": []}'),
                   (200, b'{"permissions": {"CREATE_ISSUES": {"havePermission": "true"}}}'),
                   (200, b'{"permissions": {"CREATE_ISSUES": {"havePermission": 1}}}'),
                   (400, b"no"), (403, b"no"), (404, b"no"), (500, b"boom"), (302, b"")]
        for answer in [*answers, OSError("timed out")]:
            self.fake.intercept = nth_of_every("/mypermissions", answer)
            for value in (None, "allowed"):
                self.mark(value)
                self.refused("cannot tell whether you may create tickets in DEMO")

    def test_a_project_type_that_cannot_be_told_refuses_until_marked_allowed(self):
        for kind in (None, "", 3):
            self.fake.project_types = {"DEMO": kind}
            self.mark(None)
            self.refused("cannot tell what kind of project DEMO is")
        self.mark("allowed")
        self.allowed()

    def test_a_permission_taken_away_after_the_dry_run_refuses_the_create(self):
        path = self.write_plan(plan(ticket("a")))
        shown = self.fingerprint(self.run_main("ticket", "create", str(path), "--dry-run")[1])
        self.fake.cannot_create = {"DEMO"}
        code, out = self.run_main("ticket", "create", str(path), "--approved", shown)
        self.assertEqual((code, self.fake.writes), (2, []), out)


def nth_of_every(path_part, answer):
    """An intercept answering every request to such a path with `answer`, a (status, bytes) or an exception."""
    def intercept(method, path, body):
        if path_part not in path:
            return None
        if isinstance(answer, BaseException):
            raise answer
        return answer
    return intercept


if __name__ == "__main__":
    unittest.main()
