"""`adria mytime ...` through main(): what is printed, which exit code, and the approval a write needs."""
import contextlib
import datetime as dt
import io
import json
from pathlib import Path
from unittest import mock

from adria_bt import commands, config
from adria_bt.jira import Jira

from .fake_mytime import CONSTANTS
from .test_timesheet_log import FRI, MON, THU, TUE, WED, TimesheetCase, entry


class CliCase(TimesheetCase):
    def setUp(self):
        super().setUp()
        for patcher in (
                mock.patch.object(commands, "_jira", lambda dry_run=False: Jira(self.fake.client(), dry_run=dry_run)),
                mock.patch.object(config, "site", lambda: {"mytime": CONSTANTS})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(["mytime", *argv])
        return code, out.getvalue()

    def fingerprint(self, out):
        [line] = [line for line in out.splitlines() if line.startswith("plan: ")]
        return line.split()[1]


class Week(CliCase):
    def test_week_prints_the_weeks_two_by_default(self):
        self.app.add(MON, "DEMO-5", 8)
        code, out = self.run_main("week", "--until", TUE)
        self.assertEqual(code, 0)
        self.assertIn("week of 2026-11-09", out)
        self.assertIn("      DEMO-5 8h In Office | work", out)
        self.assertEqual(out.splitlines()[-1], "gaps up to 2026-11-17: 2026-11-09 8h, 2026-11-10 8h, 2026-11-11 8h, "
                                               "2026-11-12 8h, 2026-11-13 8h, 2026-11-17 8h")

    def test_until_defaults_to_today_and_json_gives_the_same_view(self):
        code, out = self.run_main("week", "--weeks", "1", "--json")
        self.assertEqual(code, 0)
        view = json.loads(out)
        self.assertEqual(view["until"], dt.date.today().isoformat())
        self.assertEqual(len(view["weeks"]), 1)

    def test_bad_options_are_usage_errors(self):
        for argv in (["week", "--weeks", "0"], ["week", "--until", "17/11/2026"], ["submit", "--week", "20261116"],
                     ["log", "plan.json", "--dry-run", "--approved", "abc"]):
            with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
                self.run_main(*argv)
            self.assertEqual(ctx.exception.code, 1, argv)

    def test_json_keeps_the_codes_that_the_text_replaces_with_labels(self):
        for ticket, kind in (("DEMO-5", "NORMAL"), ("DEMO-6", "REMOTE"), ("DEMO-7", "DEPLACEMENT"),
                             ("DEMO-9", "HORS_PRODUCTION")):
            self.app.add(MON, ticket, 2, kind)
        code, out = self.run_main("week", "--weeks", "1", "--until", MON, "--json")
        self.assertEqual(code, 0, out)
        self.assertEqual([e["type"] for e in json.loads(out)["weeks"][0]["days"][0]["entries"]],
                         ["NORMAL", "REMOTE", "DEPLACEMENT", "HORS_PRODUCTION"])

    def test_an_answer_that_holds_the_context_token_is_shown_without_it(self):
        self.app.add(MON, "DEMO-5", 8)
        self.app.functions["getApprobationForPeriodAndProject"] = {"status": 500, "message": "bad context-token"}
        for flags in ([], ["--json"]):
            code, out = self.run_main("week", "--weeks", "1", "--until", TUE, *flags)
            self.assertEqual(code, 0, out)
            self.assertNotIn("context-token", out)
            self.assertIn("bad <redacted>", out)

    def test_a_mytime_failure_is_an_error_not_an_empty_week(self):
        self.app.fail("getUserImputationsGroupedBy", "error")
        code, out = self.run_main("week", "--weeks", "1", "--until", TUE)
        self.assertEqual(code, 3)
        self.assertTrue(out.startswith("error: getUserImputationsGroupedBy"), out)


class Log(CliCase):
    def plan(self, *entries):
        path = Path(config.home()).parent / "plan.json"
        path.write_text(json.dumps({"entries": list(entries)}), encoding="utf-8")
        return str(path)

    def test_the_dry_run_shows_entries_days_calls_and_fingerprint_and_writes_nothing(self):
        path = self.plan(entry(hours=4))
        code, out = self.run_main("log", path, "--dry-run")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "2026-11-16 DEMO-5 4h In Office [Development] | build the export")
        self.assertEqual(lines[1], "  2026-11-16: 0h logged + 4h planned = 4h")
        self.assertTrue(lines[2].startswith("DRY-RUN SaveImputation contextToken=<redacted> {"))
        self.assertRegex(lines[3], r"^plan: [0-9a-f]{12}$")
        self.assertEqual(lines[4:], ["dry run OK, nothing written"])
        self.assertEqual(self.app.writes, [])

    def test_labels_are_for_the_reader_only_the_requests_and_fingerprint_keep_the_codes(self):
        """72a7499042b4 is what this plan hashed to when the entry lines showed the codes."""
        self.run_main("leave", "holiday=DEMO-9")
        path = self.plan(entry(hours=4), entry(WED, "DEMO-9", description="holiday"))
        _, out = self.run_main("log", path, "--dry-run")
        self.assertIn("DEMO-9 8h Transversal Activities [Development]", out)
        self.assertIn('"type": {"value": "HORS_PRODUCTION", "label": "Transversal Activities"}', out)
        self.assertEqual(self.fingerprint(out), "72a7499042b4")

    def test_the_approved_run_writes_and_reads_back(self):
        path = self.plan(entry(hours=4))
        _, out = self.run_main("log", path, "--dry-run")
        code, out = self.run_main("log", path, "--approved", self.fingerprint(out))
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[2:], ["written 2026-11-16 DEMO-5 4h", "read back: 2026-11-16 4h"])
        self.assertEqual(len(self.app.writes), 1)

    def test_no_write_without_the_fingerprint_of_these_bytes(self):
        path = self.plan(entry(hours=4))
        code, out = self.run_main("log", path)
        self.assertEqual(code, 2)
        self.assertIn("no log without a dry run", out)
        _, dry = self.run_main("log", path, "--dry-run")
        self.plan(entry(hours=8))
        code, out = self.run_main("log", path, "--approved", self.fingerprint(dry))
        self.assertEqual(code, 2)
        self.assertIn("the plan changed since the dry run", out)
        self.assertEqual(self.app.writes, [])

    def changed_between_the_runs(self, change):
        path = self.plan(entry(hours=4))
        _, dry = self.run_main("log", path, "--dry-run")
        change()
        code, out = self.run_main("log", path, "--approved", self.fingerprint(dry))
        self.assertEqual(code, 2, out)
        self.assertIn("REFUSED, nothing written:\n  the plan changed since the dry run", out)
        self.assertEqual(self.app.writes, [])
        return out

    def test_a_budget_line_that_changed_since_the_dry_run_is_refused_and_the_new_one_shown(self):
        self.app.phases["DEMO"].append({"idPhase": 12, "nomPhase": "Run", "closed": False})
        out = self.changed_between_the_runs(lambda: self.app.default_phases.update({"DEMO-5": "Run"}))
        self.assertIn("[Run]", out)

    def test_a_leave_ticket_stored_as_travel_since_the_dry_run_is_refused(self):
        self.run_main("leave", "holiday=DEMO-9")
        path = self.plan(entry(ticket="DEMO-9"))
        _, dry = self.run_main("log", path, "--dry-run")

        def turn_into_travel():
            config.write_json(config.home() / "profile.json", {"leave": {"travel": "DEMO-9"}})
        turn_into_travel()
        code, out = self.run_main("log", path, "--approved", self.fingerprint(dry))
        self.assertEqual(code, 2, out)
        self.assertIn(" 8h Deplacement [", out)
        self.assertIn("the plan changed since the dry run", out)
        self.assertEqual(self.app.writes, [])

    def test_a_ticket_retitled_since_the_dry_run_is_refused(self):
        self.changed_between_the_runs(lambda: self.fake.issues["DEMO-5"]["fields"].update(summary="Something else"))

    def test_a_week_submitted_after_the_dry_run_refuses_the_approved_run(self):
        path = self.plan(entry(hours=4))
        _, out = self.run_main("log", path, "--dry-run")
        self.app.approvals[("DEMO", "11-16-2026")] = {"id": 1, "status": "WAITING_FOR_APPROVAL"}
        for flags in (["--dry-run"], ["--approved", self.fingerprint(out)]):
            self.assertEqual(self.run_main("log", path, *flags),
                             (2, "REFUSED, nothing written:\n  2026-11-16 DEMO-5: the week of 2026-11-16 is already "
                                 "submitted for DEMO (WAITING_FOR_APPROVAL)\n"))
        self.assertEqual(self.app.writes, [])

    def test_a_refused_plan_calls_neither_write(self):
        path = self.plan(entry(), entry("2026-11-14"))
        for flags in (["--dry-run"], ["--approved", "abc"]):
            code, out = self.run_main("log", path, *flags)
            self.assertEqual((code, out), (2, "REFUSED, nothing written:\n  2026-11-14 DEMO-5: weekend\n"))
        self.assertEqual(self.app.writes, [])

    def test_a_partial_write_exits_4_and_a_refused_first_write_exits_3(self):
        path = self.plan(entry(), entry(TUE))
        approved = self.fingerprint(self.run_main("log", path, "--dry-run")[1])
        self.app.fail("SaveImputation", "rejected")
        code, out = self.run_main("log", path, "--approved", approved)
        self.assertEqual(code, 3)
        self.assertIn("nothing written", out)
        self.app.fail("SaveImputation", "no-answer", on=3)
        code, out = self.run_main("log", path, "--approved", approved)
        self.assertEqual(code, 4)
        self.assertIn("PARTIAL, some changes were written:\n  written 2026-11-16 DEMO-5 8h\n"
                      "  sent, outcome unknown: 2026-11-17 DEMO-5 8h\nthen it failed: ", out)


class Leave(CliCase):
    def test_leave_stores_and_lists(self):
        self.assertEqual(self.run_main("leave", "holiday=DEMO-9"), (0, "stored: holiday = DEMO-9 (Leave)\n"))
        self.assertEqual(self.run_main("leave"),
                         (0, "holiday: DEMO-9\nvacation: not set\nsick: not set\ntravel: not set\n"))


class Submit(CliCase):
    def setUp(self):
        super().setUp()
        for iso in (MON, TUE, WED, THU, FRI):
            self.app.add(iso, "DEMO-5", 8)

    def dry_run(self):
        code, out = self.run_main("submit", "--week", WED, "--dry-run")
        self.assertEqual(code, 0, out)
        return out

    def test_the_dry_run_then_the_approved_submission(self):
        out = self.dry_run()
        lines = out.splitlines()
        self.assertEqual(lines[:2], ["week of 2026-11-16: 40h", "DEMO: 5 entries, 40h -> team lead Lead One"])
        self.assertTrue(lines[2].startswith("DRY-RUN SaveApprobation contextToken=<redacted> {"))
        self.assertEqual(lines[4], "dry run OK, nothing submitted")
        self.assertEqual(self.app.writes, [])
        code, out = self.run_main("submit", "--week", WED, "--approved", self.fingerprint(out))
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[-1], "submitted DEMO week of 2026-11-16: status WAITING_FOR_APPROVAL")

    def test_no_submission_without_a_dry_run_and_nothing_is_even_read(self):
        code, out = self.run_main("submit", "--week", WED)
        self.assertEqual(code, 2)
        self.assertIn("no submit without a dry run", out)
        self.assertEqual(self.app.calls, [])

    def test_a_week_that_changed_since_the_dry_run_is_refused(self):
        approved = self.fingerprint(self.dry_run())
        self.app.entries[0]["description"] = "edited since"
        code, out = self.run_main("submit", "--week", WED, "--approved", approved)
        self.assertEqual(code, 2)
        self.assertIn("REFUSED, nothing written:\n  the week changed since the dry run", out)
        self.assertEqual(self.app.writes, [])

    def test_a_refused_submission_calls_neither_write(self):
        self.app.entries.pop()
        for flags in (["--dry-run"], ["--approved", "abc"]):
            code, out = self.run_main("submit", "--week", WED, *flags)
            self.assertEqual(code, 2)
            self.assertIn("2026-11-20 0h", out)
        self.assertEqual(self.app.writes, [])

    def test_a_week_already_submitted_has_nothing_to_submit(self):
        self.app.approvals[("DEMO", "11-16-2026")] = {"id": 1, "status": "WAITING_FOR_APPROVAL"}
        code, out = self.run_main("submit", "--week", WED, "--approved", "abc")
        self.assertEqual((code, out.splitlines()[1:]),
                         (0, ["DEMO: already submitted (WAITING_FOR_APPROVAL), skipped", "nothing to submit"]))
        self.assertEqual(self.app.writes, [])
