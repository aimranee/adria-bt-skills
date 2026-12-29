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

    def two_open_lines(self):
        """A service-desk ticket: no default line, which MyTime says with `{}`, and several open ones."""
        self.app.phases["DEMO"] = [{"idPhase": 1, "nomPhase": "Build", "closed": False},
                                   {"idPhase": 2, "nomPhase": "Run", "closed": False},
                                   {"idPhase": 3, "nomPhase": "Old", "closed": True}]
        self.app.default_phases["DEMO-5"] = {}

    def test_the_dry_run_shows_the_named_budget_line(self):
        self.two_open_lines()
        code, out = self.run_main("log", self.plan(entry(budgetLine="Run")), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[0], "2026-11-16 DEMO-5 8h In Office [Run] | build the export")
        self.assertIn('"label": "Run"', out)
        self.assertEqual(self.app.writes, [])

    def test_another_budget_line_than_the_one_shown_is_refused_by_the_fingerprint(self):
        self.two_open_lines()
        _, dry = self.run_main("log", self.plan(entry(budgetLine="Run")), "--dry-run")
        code, out = self.run_main("log", self.plan(entry(budgetLine="Build")), "--approved", self.fingerprint(dry))
        self.assertEqual(code, 2, out)
        self.assertIn("REFUSED, nothing written:\n  the plan changed since the dry run", out)
        self.assertEqual(self.app.writes, [])

    def test_every_budget_line_refusal_sends_no_entry(self):
        self.two_open_lines()
        for default, more, said in (({}, {}, 'name one of them in "budgetLine"'),
                                    ({}, {"budgetLine": "Gone"}, "has no open budget line named"),
                                    ({}, {"budgetLine": "Old"}, "has no open budget line named"),
                                    ({}, {"budgetLine": ""}, "budgetLine must be the name"),
                                    ("Build", {"budgetLine": "Run"}, "its default budget line is 'Build'"),
                                    ("Old", {}, "is closed"),
                                    ({"nomPhase": "Run"}, {"budgetLine": "Run"}, "getPhaseDefaultValue")):
            self.app.default_phases["DEMO-5"] = default
            path = self.plan(entry(hours=4, **more), entry(TUE, "DEMO-7"))   # the other entry is a good one
            self.app.default_phases["DEMO-7"] = "Build"
            for flags in (["--dry-run"], ["--approved", "000000000000"]):
                code, out = self.run_main("log", path, *flags)
                self.assertEqual(code, 3 if said == "getPhaseDefaultValue" else 2, (default, more, out))
                self.assertIn(said, out)
        self.assertEqual(self.app.writes, [])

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
                         (0, "holiday: DEMO-9\nvacation: not set\nsick: not set\ntravel: not set\nparental: not set\n"))


class PrintedTitles(CliCase):
    """A Jira title cannot break, erase or reorder a line of what the user reads; what is sent keeps it."""

    TITLE = "Conge\nannuel\x1b[2K\u0085 \u2028\u2029de\u202e Demo"
    SHOWN = "Conge annuel [2K de Demo"

    def setUp(self):
        super().setUp()
        self.fake.issues["DEMO-9"]["fields"]["summary"] = self.TITLE

    def test_it_is_cleaned_when_stored_and_when_found(self):
        self.assertEqual(self.run_main("leave", "vacation=DEMO-9"),
                         (0, f"stored: vacation = DEMO-9 ({self.SHOWN})\n"))
        self.assertEqual(self.run_main("leave", "--find", "vacation"), (0, f"DEMO-9 {self.SHOWN} [no epic]\n"))

    def test_it_is_cleaned_in_the_dry_run_the_user_approves_and_sent_as_it_is(self):
        self.run_main("leave", "vacation=DEMO-9")
        path = Path(config.home()).parent / "plan.json"
        path.write_text(json.dumps({"entries": [entry(ticket="DEMO-9")]}), encoding="utf-8")
        code, out = self.run_main("log", str(path), "--dry-run")
        self.assertEqual(code, 0, out)
        lines = out.split("\n")
        self.assertTrue(lines[0].endswith(f'| leave ticket "{self.SHOWN}", assigned to nobody'), lines[0])
        for hidden in ("\x1b", "\u0085", "\u2028", "\u2029", "\u202e"):
            self.assertNotIn(hidden, out, repr(hidden))
        [call] = [line for line in lines if line.startswith("DRY-RUN SaveImputation ")]
        self.assertEqual(json.loads(call[call.index("{"):])["issue"]["summary"], self.TITLE, "the request shown is exact")
        code, out = self.run_main("log", str(path), "--approved", self.fingerprint(out))
        self.assertEqual(code, 0, out)
        [(_, payload)] = self.app.writes
        self.assertEqual(payload["issue"]["summary"], self.TITLE)


class FindLeave(CliCase):
    def setUp(self):
        super().setUp()
        del self.fake.issues["DEMO-9"]  # each test says which shared tickets there are

    def shared(self, key, summary, parent=None, **more):
        self.fake.add_ticket(key, summary, parent=parent, **more)
        self.as_shared(key)

    def find(self, kind):
        code, out = self.run_main("leave", "--find", kind)
        self.assertEqual(code, 0, out)
        return out.splitlines()

    def test_a_shared_ticket_is_shown_with_its_epic(self):
        self.shared("DEMO-9", "Conges (Vacation leave)", parent="DEMO-1")
        self.assertEqual(self.find("vacation"), ["DEMO-9 Conges (Vacation leave) [epic DEMO-1]"])

    def test_titles_with_and_without_accents_are_both_found(self):
        self.shared("DEMO-12", "Congé annuel", parent="DEMO-1")
        self.shared("DEMO-13", "CONGE ANNUEL", parent="DEMO-1")
        self.shared("DEMO-14", "Vacances", parent="DEMO-1")
        self.assertEqual(self.find("vacation"), ["DEMO-12 Congé annuel [epic DEMO-1]",
                                                 "DEMO-13 CONGE ANNUEL [epic DEMO-1]",
                                                 "DEMO-14 Vacances [epic DEMO-1]"])

    def test_sick_parental_and_holiday_titles_are_not_vacation_and_show_under_their_own_kind(self):
        self.shared("DEMO-12", "Congé annuel", parent="DEMO-1")
        self.shared("DEMO-13", "CONGE MALADIE", parent="DEMO-1")
        self.shared("DEMO-14", "Congé de paternité", parent="DEMO-1")
        self.shared("DEMO-15", "Congé (Maternity leave)", parent="DEMO-1")
        self.shared("DEMO-16", "Congés jours fériés", parent="DEMO-1")
        self.shared("DEMO-17", "Déplacement client", parent="DEMO-1")
        for kind, keys in (("vacation", ["DEMO-12"]), ("sick", ["DEMO-13"]), ("parental", ["DEMO-14", "DEMO-15"]),
                           ("holiday", ["DEMO-16"]), ("travel", ["DEMO-17"])):
            self.assertEqual([line.split()[0] for line in self.find(kind)], keys, kind)

    def test_a_mission_is_travel_but_a_word_that_only_contains_it_is_not(self):
        self.shared("DEMO-12", "Déplacement client A", parent="DEMO-1")
        self.shared("DEMO-13", "Mission client B", parent="DEMO-1")
        self.shared("DEMO-14", "Travel permissions", parent="DEMO-1")
        self.shared("DEMO-15", "Permissions and commissions", parent="DEMO-1")
        self.assertEqual([line.split()[0] for line in self.find("travel")], ["DEMO-12", "DEMO-13", "DEMO-14"])

    def test_only_tickets_that_could_be_stored_are_shown(self):
        self.shared("DEMO-12", "Conge epic", kind="Epic", level=1)
        self.shared("DEMO-13", "Conge sub-task", parent="DEMO-5", kind="Sub-task", level=-1)
        self.shared("DEMO-14", "Conge done", parent="DEMO-1")
        self.fake.issues["DEMO-14"]["fields"]["status"]["name"] = "Done"
        self.fake.add_ticket("DEMO-15", "Conge of a colleague", parent="DEMO-1")
        self.as_shared("DEMO-15")
        self.fake.issues["DEMO-15"]["fields"]["assignee"] = {"accountId": "acc-other"}
        self.fake.add_ticket("DEMO-16", "Conge in a software project", parent="DEMO-1")
        self.fake.issues["DEMO-16"]["fields"].update(assignee=None,
                                                     project={"key": "DEMO", "projectTypeKey": "software"})
        self.shared("DEMO-17", "Conge held by me", parent="DEMO-1")
        self.fake.issues["DEMO-17"]["fields"]["assignee"] = {"accountId": "acc-me"}
        self.assertEqual(self.find("vacation"), ["DEMO-17 Conge held by me [epic DEMO-1]"])

    def test_tickets_under_an_epic_come_first_then_each_group_by_key_number(self):
        for key, parent in (("DEMO-100", None), ("DEMO-30", "DEMO-1"), ("DEMO-12", None), ("DEMO-9", "DEMO-1")):
            self.shared(key, "Conge annuel", parent=parent)
        self.assertEqual(self.find("vacation"), ["DEMO-9 Conge annuel [epic DEMO-1]",
                                                 "DEMO-30 Conge annuel [epic DEMO-1]",
                                                 "DEMO-12 Conge annuel [no epic]",
                                                 "DEMO-100 Conge annuel [no epic]"])

    def test_a_ticket_stored_with_another_entry_type_is_not_shown_as_it_could_not_be_stored(self):
        self.shared("DEMO-12", "Conges et deplacements", parent="DEMO-1")
        self.run_main("leave", "travel=DEMO-12")
        self.assertEqual(self.find("vacation"), ["no shared vacation ticket found"])
        self.assertEqual(self.find("travel"), ["DEMO-12 Conges et deplacements [epic DEMO-1]"])

    def test_a_search_that_fills_its_page_says_there_may_be_more(self):
        for n in range(200, 301):
            self.shared(f"DEMO-{n}", "Conge maladie", parent="DEMO-1")
        self.assertEqual(self.find("vacation"), ["no shared vacation ticket found",
                                                 "only the first 100 matches were read; there may be more"])

    def test_nothing_found_is_said_and_is_not_an_error(self):
        self.shared("DEMO-13", "Conge maladie", parent="DEMO-1")
        self.assertEqual(self.find("vacation"), ["no shared vacation ticket found"])
        self.assertEqual(self.find("travel"), ["no shared travel ticket found"])

    def test_nothing_is_stored_and_no_write_is_sent(self):
        self.shared("DEMO-9", "Conge annuel", parent="DEMO-1")
        self.find("vacation")
        self.assertFalse((config.home() / "profile.json").exists())
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.app.calls, [])

    def test_find_takes_no_assignment_and_only_a_known_kind(self):
        for argv in (["--find", "vacation", "vacation=DEMO-9"], ["vacation=DEMO-9", "--find", "vacation"],
                     ["--find", "party"], ["--find"]):
            with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
                self.run_main("leave", *argv)
            self.assertEqual(ctx.exception.code, 1, argv)
        self.assertEqual(self.fake.calls, [])

    def test_the_query_holds_both_spellings_of_every_french_word(self):
        wanted = {"holiday": ["ferie", "férié", "holiday"],
                  "vacation": ["conge", "congé", "vacation", "vacance", "leave"],
                  "sick": ["maladie", "sick"],
                  "travel": ["deplacement", "déplacement", "mission", "travel"],
                  "parental": ["paternite", "paternité", "maternite", "maternité", "paternity", "maternity",
                               "parental"]}
        for kind, words in wanted.items():
            self.fake.calls.clear()
            self.find(kind)
            [jql] = [body["jql"] for _, path, body in self.fake.calls if path == "/rest/api/3/search/jql"]
            terms = " OR ".join(f'summary ~ "{word}*"' for word in words)
            self.assertEqual(jql, "projectType = business AND issuetype not in subTaskIssueTypes() AND "
                                  f"statusCategory != Done AND ({terms}) ORDER BY key", kind)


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
