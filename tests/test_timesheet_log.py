"""Logging entries: what a plan is refused for, what is sent, and what is reported when a write fails."""
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import config, timesheet
from adria_bt.jira import Jira, Partial, Refused
from adria_bt.mytime import MyTime, MyTimeError, NotSaved

from .fake_jira import FakeJira
from .fake_mytime import CONSTANTS

# The week of Monday 2026-11-16, seen on its Friday.
MON, TUE, WED, THU, FRI = ("2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20")
TODAY = dt.date(2026, 11, 20)


def entry(date=MON, ticket="DEMO-5", hours=8, description="build the export", **more):
    return {"date": date, "ticket": ticket, "hours": hours, "description": description, **more}


class TimesheetCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ADRIA_BT_HOME"] = str(Path(tmp.name) / "home")
        self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")
        self.fake = FakeJira()
        self.app = self.fake.mytime
        for key in ("DEMO-5", "DEMO-6"):
            self.ticket(key, self.fake.issues[key])
        self.fake.add_ticket("DEMO-7", "Fix the list")
        self.ticket("DEMO-7", self.fake.issues["DEMO-7"])
        self.fake.add_ticket("DEMO-9", "Leave")
        self.ticket("DEMO-9", self.fake.issues["DEMO-9"])
        self.as_shared("DEMO-9")
        self.out = []

    def as_shared(self, key):
        """A leave ticket as the real ones are: nobody's, in a business project."""
        fields = self.fake.issues[key]["fields"]
        fields["assignee"] = None
        fields["project"] = {**fields["project"], "projectTypeKey": "business"}

    def ticket(self, key, issue):
        issue["fields"]["summary"] = issue["fields"]["summary"] or f"Summary of {key}"
        issue["fields"]["created"] = "2026-11-02T09:00:00.000+0100"

    def leave(self, **kinds):
        config.write_json(config.home() / "profile.json", {"leave": kinds})

    def mytime(self, dry_run=False):
        return MyTime(self.fake.client(), CONSTANTS, dry_run=dry_run, out=self.out.append)

    def prepare(self, *entries, mytime=None):
        return timesheet.prepare_log(Jira(self.fake.client()), mytime or self.mytime(), {"entries": list(entries)}, TODAY)

    def send(self, *entries, dry_run=False):
        mytime = self.mytime(dry_run)
        timesheet.send_log(mytime, self.prepare(*entries, mytime=mytime), self.out.append)

    def refused(self, *entries):
        with self.assertRaises(Refused) as ctx:
            self.prepare(*entries)
        self.assertEqual(self.app.writes, [])
        return ctx.exception.reasons


class Plan(TimesheetCase):
    def test_an_entry_becomes_the_payload_the_app_expects(self):
        prepared = self.prepare(entry(hours=4))
        self.assertEqual(prepared.items, [("2026-11-16 DEMO-5 4h", "SaveImputation", {
            "issue": {"key": "DEMO-5", "value": "DEMO-5", "label": "DEMO-5 Summary of DEMO-5",
                      "summary": "Summary of DEMO-5", "type": "Story", "created": "2026-11-02T09:00:00.000+0100",
                      "parentKey": None},
            "spentTimeDate": "2026-11-16", "timeSpent": "4h", "timeSpentInHours": 4,
            "phase": {"value": 11, "label": "Development", "closed": False},
            "type": {"value": "NORMAL", "label": "In Office"}, "description": "build the export",
            "projectKey": "DEMO"})])

    def test_each_entry_and_each_day_are_shown(self):
        self.app.add(MON, "DEMO-7", 2)
        self.assertEqual(self.prepare(entry(hours=4), entry(TUE, "DEMO-7", 8, type="REMOTE")).lines, [
            "2026-11-16 DEMO-5 4h In Office [Development] | build the export",
            "2026-11-17 DEMO-7 8h Remote [Development] | build the export",
            "  2026-11-16: 2h logged + 4h planned = 6h",
            "  2026-11-17: 0h logged + 8h planned = 8h"])

    def test_a_type_without_a_label_is_shown_as_its_code(self):
        with mock.patch.dict(timesheet.TYPES, {"NORMAL": ""}):
            self.assertEqual(self.prepare(entry()).lines[0],
                             "2026-11-16 DEMO-5 8h NORMAL [Development] | build the export")

    def test_a_weekend_and_a_future_date_are_refused(self):
        self.assertEqual(self.refused(entry("2026-11-14")), ["2026-11-14 DEMO-5: weekend"])
        self.assertEqual(self.refused(entry("2026-11-23")), ["2026-11-23 DEMO-5: in the future"])

    def test_hours_must_be_a_whole_number_from_1_to_8(self):
        for hours in (0, 9, -1, 1.5, 4.0, "4", True, None):
            self.assertEqual(self.refused(entry(hours=hours)), ["2026-11-16 DEMO-5: hours must be a whole number from 1 to 8"],
                             repr(hours))

    def test_a_ticket_day_already_logged_is_refused(self):
        self.app.add(MON, "DEMO-5", 2)
        self.assertEqual(self.refused(entry(hours=2)), ["2026-11-16 DEMO-5: already logged that day"])

    def test_the_same_ticket_twice_on_a_day_inside_one_plan_is_refused(self):
        self.assertEqual(self.refused(entry(hours=2), entry(hours=3)), ["2026-11-16 DEMO-5: twice in the plan"])

    def test_a_type_outside_the_four_is_refused(self):
        self.assertEqual(self.refused(entry(type="HOLIDAY")),
                         ["2026-11-16 DEMO-5: type 'HOLIDAY' is not one of NORMAL, REMOTE, DEPLACEMENT, HORS_PRODUCTION"])
        # MyTime's label is for reading only: a plan names the type by its code
        self.assertEqual(self.refused(entry(type="In Office")),
                         ["2026-11-16 DEMO-5: type 'In Office' is not one of NORMAL, REMOTE, DEPLACEMENT, HORS_PRODUCTION"])

    def test_a_ticket_assigned_to_someone_else_is_refused(self):
        self.assertEqual(self.refused(entry(ticket="DEMO-6")), ["2026-11-16 DEMO-6: not assigned to you"])

    def test_a_ticket_that_does_not_exist_is_refused(self):
        self.assertEqual(self.refused(entry(ticket="DEMO-404")),
                         ["2026-11-16 DEMO-404: no such ticket, or you cannot see it"])

    def test_a_day_over_8_hours_is_refused_counting_what_is_already_logged(self):
        self.app.add(MON, "DEMO-7", 6)
        self.assertEqual(self.refused(entry(hours=3)), ["2026-11-16: 6h logged + 3h planned is over 8h"])

    def test_every_reason_is_given_and_one_bad_entry_refuses_the_whole_plan(self):
        self.assertEqual(len(self.refused(entry(), entry("2026-11-14"), entry(TUE, "DEMO-6"))), 2)

    def test_a_plan_that_is_not_shaped_like_one_is_refused(self):
        for plan in ([], {}, {"entries": []}, {"entries": "x"}, {"entries": [1]}, {"entries": [entry()], "week": 1}):
            with self.assertRaises(Refused, msg=repr(plan)):
                timesheet.prepare_log(Jira(self.fake.client()), self.mytime(), plan, TODAY)
        for bad in (entry("16/11/2026"), entry("20261116"), entry("2026-02-30"), entry(ticket="demo-5"),
                    entry(description=""), entry(description="two\nlines"), entry(description=None),
                    entry(description="a\x1b[2Kb"), entry(description="a\u2028b"), entry(description="a\u202eb"),
                    entry(Type="REMOTE"), {"date": MON, "issue": "DEMO-5", "hours": 8, "description": "x"}):
            self.refused(bad)
        self.assertEqual(self.app.writes, [])


class MovedTicket(TimesheetCase):
    """Jira answers an old key with the ticket under its new one."""

    def setUp(self):
        super().setUp()
        moved = json.dumps(self.fake._shown("DEMO-5")).encode()
        self.fake.intercept = lambda method, path, body: (
            (200, moved) if path.startswith("/rest/api/3/issue/OLD-5?") else None)

    def test_an_old_key_in_the_plan_is_refused_with_the_current_one(self):
        self.assertEqual(self.refused(entry(ticket="OLD-5")),
                         ["2026-11-16 OLD-5: this ticket is now DEMO-5; use that key"])

    def test_a_day_logged_under_the_old_key_counts_for_the_new_one(self):
        self.app.add(MON, "OLD-5", 4)
        self.assertEqual(self.refused(entry(hours=4)), ["2026-11-16 DEMO-5: already logged that day, as OLD-5"])

    def test_a_logged_ticket_that_can_no_longer_be_read_stops_nothing(self):
        self.app.add(MON, "GONE-1", 4)
        self.assertEqual(len(self.prepare(entry(hours=4)).items), 1)


class BudgetLine(TimesheetCase):
    def setUp(self):
        super().setUp()
        self.app.phases["DEMO"] = [{"idPhase": 1, "nomPhase": "Build", "closed": False},
                                   {"idPhase": 2, "nomPhase": "Run", "closed": False}]

    def line(self):
        return self.prepare(entry()).items[0][2]["phase"]["label"]

    def test_the_default_line_is_taken_by_name(self):
        self.app.default_phases["DEMO-5"] = "Run"
        self.assertEqual(self.line(), "Run")

    def test_without_a_default_the_only_open_line_is_taken(self):
        self.app.default_phases["DEMO-5"] = None
        self.app.phases["DEMO"][0]["closed"] = True
        self.assertEqual(self.line(), "Run")

    def test_no_default_and_several_open_lines_is_refused(self):
        self.app.default_phases["DEMO-5"] = "Gone"
        self.assertEqual(self.refused(entry()),
                         ['2026-11-16 DEMO-5: no default budget line and 2 open ones (Build, Run); name one of them in '
                          '"budgetLine" of the entry'])

    def test_a_closed_default_line_is_refused_not_replaced(self):
        self.app.default_phases["DEMO-5"] = "Build"
        self.app.phases["DEMO"][0]["closed"] = True
        self.assertEqual(self.refused(entry()), ["2026-11-16 DEMO-5: its default budget line 'Build' is closed"])

    def test_no_line_at_all_is_refused(self):
        self.app.phases["DEMO"] = []
        self.assertEqual(self.refused(entry()),
                         ["2026-11-16 DEMO-5: no default budget line and 0 open ones; set one in MyTime"])


    def named(self, name):
        return self.prepare(entry(budgetLine=name)).items[0][2]["phase"]

    def test_an_empty_object_means_the_ticket_has_no_default_line(self):
        self.app.default_phases["DEMO-5"] = {}
        self.assertEqual(self.named("Run"), {"value": 2, "label": "Run", "closed": False})
        self.app.phases["DEMO"][0]["closed"] = True
        self.assertEqual(self.line(), "Run")

    def test_any_other_object_is_still_an_unusable_answer(self):
        self.app.default_phases["DEMO-5"] = {"nomPhase": "Run"}
        with self.assertRaises(MyTimeError):
            self.prepare(entry(budgetLine="Run"))

    def test_the_named_line_is_taken_and_shown(self):
        self.app.default_phases["DEMO-5"] = None
        batch = self.prepare(entry(budgetLine="Run"))
        self.assertEqual(batch.items[0][2]["phase"]["label"], "Run")
        self.assertIn("[Run]", batch.lines[0])

    def test_a_name_that_is_not_one_open_line_is_refused(self):
        self.app.default_phases["DEMO-5"] = None
        for name in ("run", "Gone"):
            self.assertEqual(self.refused(entry(budgetLine=name)),
                             [f"2026-11-16 DEMO-5: DEMO has no open budget line named {name!r}; the open ones: Build, Run"])
        self.app.phases["DEMO"][1]["closed"] = True
        self.assertIn("DEMO has no open budget line named", self.refused(entry(budgetLine="Run"))[0])
        self.app.phases["DEMO"][1] = {"idPhase": 3, "nomPhase": "Build", "closed": False}
        self.assertIn("DEMO has 2 open budget lines named", self.refused(entry(budgetLine="Build"))[0])

    def test_a_default_written_a_little_differently_is_the_default_when_no_line_is_named(self):
        self.app.default_phases["DEMO-5"] = "build "
        self.assertEqual(self.line(), "Build")
        self.app.phases["DEMO"][0]["closed"] = True
        self.assertEqual(self.refused(entry()), ["2026-11-16 DEMO-5: its default budget line 'build ' is closed"])

    def test_a_default_that_could_be_several_lines_is_not_guessed(self):
        self.app.default_phases["DEMO-5"] = "BUILD"
        self.app.phases["DEMO"][1]["nomPhase"] = "build"
        self.app.phases["DEMO"].append({"idPhase": 3, "nomPhase": "Run", "closed": False})
        self.assertEqual(self.refused(entry()),
                         ["2026-11-16 DEMO-5: its default budget line 'BUILD' could be Build, build; name one of them in "
                          '"budgetLine" of the entry'])
        self.assertEqual(self.named("build")["value"], 2)

    def test_a_default_that_may_be_a_closed_line_says_so(self):
        self.app.default_phases["DEMO-5"] = "BUILD"
        self.app.phases["DEMO"][0]["closed"] = True
        self.app.phases["DEMO"][1]["nomPhase"] = "build"
        self.assertIn("could be Build (closed), build; name one of them", self.refused(entry())[0])

    def test_accents_and_spaces_written_another_way_are_the_same_name(self):
        self.app.phases["DEMO"][0].update(nomPhase="De\u0301veloppement  web", closed=True)
        self.app.default_phases["DEMO-5"] = "D\u00e9veloppement web"
        self.assertIn("is closed", self.refused(entry())[0])

    def test_a_default_that_no_line_has_is_said_on_the_entry(self):
        self.app.phases["DEMO"][0]["closed"] = True
        for default, note in (("Gone", " | its default budget line 'Gone' is not one of DEMO's"), (None, "")):
            self.app.default_phases["DEMO-5"] = default
            line = self.prepare(entry()).lines[0]
            self.assertIn("[Run]", line)
            self.assertEqual(line.partition("[Run] | ")[2], entry()["description"] + note)

    def twins(self, second_closed):
        self.app.phases["DEMO"] = [{"idPhase": 1, "nomPhase": "Build", "closed": second_closed},
                                   {"idPhase": 3, "nomPhase": "Build", "closed": False},
                                   {"idPhase": 2, "nomPhase": "Run", "closed": False}]

    def test_a_default_that_a_closed_line_and_an_open_one_are_named_is_the_open_one(self):
        self.twins(True)
        for default in ("Build", "build "):
            self.app.default_phases["DEMO-5"] = default
            self.assertEqual(self.prepare(entry()).items[0][2]["phase"]["value"], 3, default)

    def test_a_default_that_two_open_lines_are_named_is_refused_as_such(self):
        self.twins(False)
        self.app.default_phases["DEMO-5"] = "Build"
        self.assertEqual(self.refused(entry()), ["2026-11-16 DEMO-5: its default budget line 'Build' is the name of 2 open "
                                                 "lines of DEMO; log this entry in MyTime itself"])

    def test_a_line_without_a_name_is_never_the_default(self):
        self.app.phases["DEMO"] = [{"idPhase": 1, "nomPhase": None, "closed": True},
                                   {"idPhase": 2, "nomPhase": "Run", "closed": False}]
        for default in ("Gone", None):
            self.app.default_phases["DEMO-5"] = default
            self.assertEqual(self.line(), "Run", default)

    def test_a_digit_written_another_way_is_another_name(self):
        self.app.phases["DEMO"][0]["nomPhase"] = "Lot 2"
        self.app.default_phases["DEMO-5"] = "Lot \u00b2"
        self.assertEqual(self.named("Run")["value"], 2)
        self.assertIn("no default budget line and 2 open ones", self.refused(entry())[0])

    def test_a_name_that_two_open_lines_share_is_logged_in_mytime_itself(self):
        self.twins(False)
        self.app.default_phases["DEMO-5"] = None
        self.assertEqual(self.refused(entry(budgetLine="Build")),
                         ["2026-11-16 DEMO-5: DEMO has 2 open budget lines named 'Build'; log this entry in MyTime itself"])

    def test_the_default_line_of_the_ticket_is_never_replaced(self):
        self.app.default_phases["DEMO-5"] = "Build"
        self.assertEqual(self.refused(entry(budgetLine="Run")),
                         ["2026-11-16 DEMO-5: its default budget line is 'Build', not 'Run'; leave \"budgetLine\" out"])
        self.assertEqual(self.named("Build")["value"], 1)
        self.app.phases["DEMO"][0]["closed"] = True
        self.assertEqual(len(self.refused(entry(budgetLine="Run"))), 1)

    def test_a_default_that_no_line_has_leaves_the_choice_open(self):
        self.app.default_phases["DEMO-5"] = "Gone"
        self.assertEqual(self.named("Run")["value"], 2)

    def test_a_default_written_a_little_differently_is_still_the_default(self):
        for default in ("Build ", "build"):
            self.app.default_phases["DEMO-5"] = default
            self.assertIn("leave \"budgetLine\" out", self.refused(entry(budgetLine="Run"))[0])
            self.assertEqual(self.named("Build")["value"], 1)

    def test_a_line_named_almost_like_the_default_never_replaces_it(self):
        self.app.phases["DEMO"][1]["nomPhase"] = "build"
        self.app.default_phases["DEMO-5"] = "Build"
        self.assertIn("leave \"budgetLine\" out", self.refused(entry(budgetLine="build"))[0])
        self.assertEqual(self.named("Build")["value"], 1)

    def test_the_name_of_a_budget_line_cannot_forge_an_entry(self):
        self.app.default_phases["DEMO-5"] = None
        name = "Run] | ok\n2026-11-17 DEMO-9 8h In Office [Dev\x1b\u202e"
        self.app.phases["DEMO"][1]["nomPhase"] = name
        batch = self.prepare(entry(budgetLine=name))
        self.assertEqual(batch.items[0][2]["phase"]["label"], name)      # sent as MyTime has it
        self.assertIn("[Run) | ok 2026-11-17 DEMO-9 8h In Office (Dev  ] | ", batch.lines[0])
        self.assertEqual(len(batch.lines[0].splitlines()), 1)

    def test_a_budget_line_that_is_not_a_name_is_refused(self):
        for bad in ("", "  ", 2, None, ["Run"]):
            self.assertIn("budgetLine must be the name of a budget line", self.refused(entry(budgetLine=bad))[0])


class LeaveTickets(TimesheetCase):
    def test_a_leave_ticket_needs_no_assignee_and_gets_its_type_whatever_the_plan_says(self):
        self.leave(holiday="DEMO-9")
        payload = self.prepare(entry(ticket="DEMO-9", type="REMOTE")).items[0][2]
        self.assertEqual(payload["type"], {"value": "HORS_PRODUCTION", "label": "Transversal Activities"})

    def test_a_parental_leave_ticket_is_stored_and_logged_as_transversal(self):
        self.assertEqual(timesheet.store_leave(Jira(self.fake.client()), "parental=DEMO-9"),
                         "stored: parental = DEMO-9 (Leave)")
        payload = self.prepare(entry(ticket="DEMO-9")).items[0][2]
        self.assertEqual(payload["type"], {"value": "HORS_PRODUCTION", "label": "Transversal Activities"})

    def test_travel_is_logged_as_deplacement(self):
        self.leave(travel="DEMO-9")
        payload = self.prepare(entry(ticket="DEMO-9")).items[0][2]
        self.assertEqual(payload["type"], {"value": "DEPLACEMENT", "label": "Deplacement"})

    def test_the_entry_line_names_the_leave_ticket_and_who_holds_it(self):
        self.leave(holiday="DEMO-9")
        self.assertEqual(self.prepare(entry(ticket="DEMO-9", description="Green March")).lines[0],
                         '2026-11-16 DEMO-9 8h Transversal Activities [Development] | Green March | leave ticket "Leave", '
                         'assigned to nobody')

    def test_a_stored_ticket_is_checked_again_when_a_plan_uses_it(self):
        self.leave(vacation="DEMO-6")  # stored before the rule, or changed since
        self.assertEqual(self.refused(entry(ticket="DEMO-6")), [
            "2026-11-16 DEMO-6: stored as your vacation ticket but cannot be one: it is assigned to someone else, "
            "its project is not a business project; store the right one with adria mytime leave"])

    def test_a_ticket_that_is_not_stored_stays_refused(self):
        self.leave(holiday="DEMO-9")
        self.assertEqual(self.refused(entry(ticket="DEMO-6")), ["2026-11-16 DEMO-6: not assigned to you"])


class Sending(TimesheetCase):
    TWO = (entry(MON), entry(TUE, "DEMO-7"), entry(WED, "DEMO-5"))

    def test_entries_are_sent_one_by_one_and_read_back(self):
        self.send(entry(MON), entry(TUE, "DEMO-7", 4))
        self.assertEqual([k for k, _ in self.app.writes], ["SaveImputation", "SaveImputation"])
        self.assertEqual(self.out, ["written 2026-11-16 DEMO-5 8h", "written 2026-11-17 DEMO-7 4h",
                                    "read back: 2026-11-16 8h, 2026-11-17 4h"])
        self.assertEqual(self.app.keys[-1], "getUserImputationsGroupedBy")

    def test_a_dry_run_prints_each_call_in_order_and_only_reads(self):
        self.send(entry(MON), entry(TUE, "DEMO-7"), dry_run=True)
        self.assertEqual(self.app.writes, [])
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(len(self.out), 2)
        self.assertTrue(self.out[0].startswith('DRY-RUN SaveImputation contextToken=<redacted> {"issue": {"key": "DEMO-5"'))
        self.assertIn('"spentTimeDate": "2026-11-17"', self.out[1])
        for line in self.out:
            self.assertNotIn("context-token", line)
            self.assertNotIn("Basic ", line)

    def failed(self, how, on):
        self.app.fail("SaveImputation", how, on)
        with self.assertRaises(Partial) as ctx:
            self.send(*self.TWO)
        return ctx.exception

    def test_a_refusal_after_a_success_lists_what_was_written_and_what_was_not(self):
        partial = self.failed("rejected", 2)
        self.assertEqual(partial.written, ["written 2026-11-16 DEMO-5 8h", "not written: 2026-11-17 DEMO-7 8h",
                                           "not sent: 2026-11-18 DEMO-5 8h"])
        self.assertIn("ERR-IMP-ADD", partial.failure)
        self.assertEqual(len(self.app.writes), 2, "nothing is retried and nothing more is sent")

    def test_an_unanswered_write_is_reported_as_unknown_even_when_it_is_the_first(self):
        for how in ("no-answer", "http500", "redirect", "timeout", "error", "empty"):
            self.app.failures.clear()
            self.app.invoked.clear()
            self.app.entries.clear()
            partial = self.failed(how, 1)
            self.assertEqual(partial.written, ["sent, outcome unknown: 2026-11-16 DEMO-5 8h",
                                               "not sent: 2026-11-17 DEMO-7 8h", "not sent: 2026-11-18 DEMO-5 8h"], how)
            self.assertEqual(len(self.app.writes), 1, how)

    def test_a_refusal_of_the_first_write_means_nothing_was_written(self):
        self.app.fail("SaveImputation", "rejected")
        with self.assertRaises(NotSaved) as ctx:
            self.send(*self.TWO)
        self.assertEqual(str(ctx.exception), "2026-11-16 DEMO-5 8h: SaveImputation: MyTime refused it: "
                                             "ERR-IMP-ADD: cannot add (the week is locked); nothing written")
        self.assertEqual(len(self.app.writes), 1)

    def test_a_read_back_that_fails_or_misses_an_entry_is_partial(self):
        for how in ("error", "empty"):
            self.app.failures.clear()
            self.app.invoked.clear()
            self.app.entries.clear()
            self.app.fail("getUserImputationsGroupedBy", how, on=2)
            with self.assertRaises(Partial) as ctx:
                self.send(entry(MON))
            self.assertEqual(ctx.exception.written, ["written 2026-11-16 DEMO-5 8h"])
            self.assertIn("read back", ctx.exception.failure)
        self.app.entries.clear()
        self.app.functions["SaveImputation"] = {"id": 1}  # says yes, keeps nothing
        with self.assertRaises(Partial) as ctx:
            self.send(entry(MON))
        self.assertIn("does not show: 2026-11-16 DEMO-5 8h", ctx.exception.failure)


class LeaveStore(TimesheetCase):
    def store(self, assignment):
        return timesheet.store_leave(Jira(self.fake.client()), assignment)

    def test_a_ticket_is_stored_for_a_kind_and_listed(self):
        self.assertEqual(self.store("holiday=DEMO-9"), "stored: holiday = DEMO-9 (Leave)")
        self.assertEqual(timesheet.render_leave(),
                         "holiday: DEMO-9\nvacation: not set\nsick: not set\ntravel: not set\nparental: not set")

    def test_storing_keeps_the_rest_of_the_profile_and_the_other_kinds(self):
        config.write_json(config.home() / "profile.json", {"accountId": "acc-me", "leave": {"sick": "DEMO-7"}})
        self.store("travel=DEMO-9")
        self.assertEqual(config.read_json(config.home() / "profile.json"),
                         {"accountId": "acc-me", "leave": {"sick": "DEMO-7", "travel": "DEMO-9"}})

    def test_it_reads_jira_once_and_writes_nothing_there(self):
        self.store("holiday=DEMO-9")
        self.assertEqual([(m, p.split("?")[0]) for m, p, _ in self.fake.calls], [("GET", "/rest/api/3/issue/DEMO-9")])

    def refused(self, assignment):
        with self.assertRaises(Refused) as ctx:
            self.store(assignment)
        self.assertEqual(timesheet.leave_tickets(), {} if not self.before else self.before)
        return ctx.exception.reasons[0]

    before = None

    def shaped(self, key="DEMO-9", level=0, assignee=None, project_type="business"):
        fields = self.fake.issues[key]["fields"]
        fields["issuetype"] = {**fields["issuetype"], "hierarchyLevel": level}
        fields["assignee"] = {"accountId": assignee} if assignee else None
        fields["project"] = {"key": "DEMO", "projectTypeKey": project_type}

    def test_only_a_ticket_like_the_real_leave_tickets_is_stored(self):
        for shape, why in (({"level": 1}, "it is an epic"), ({"level": -1}, "it is not a standard ticket"),
                           ({"assignee": "acc-other"}, "it is assigned to someone else"),
                           ({"project_type": "software"}, "its project is not a business project"),
                           ({"project_type": None}, "its project is not a business project")):
            self.shaped(**shape)
            self.assertEqual(self.refused("holiday=DEMO-9"),
                             f"DEMO-9 cannot be a leave ticket: {why}. A leave ticket is a standard ticket of a "
                             "business project, assigned to nobody or to you", shape)

    def test_a_key_the_ticket_no_longer_has_is_not_stored(self):
        moved = json.dumps(self.fake._shown("DEMO-9")).encode()
        self.fake.intercept = lambda method, path, body: (
            (200, moved) if path.startswith("/rest/api/3/issue/OLD-9?") else None)
        self.assertEqual(self.refused("holiday=OLD-9"), "OLD-9: this ticket is now DEMO-9; use that key")

    def test_a_shared_ticket_the_user_holds_is_stored(self):
        self.shaped(assignee="acc-me")
        self.assertIn("stored: holiday = DEMO-9", self.store("holiday=DEMO-9"))

    def test_a_ticket_that_does_not_exist_is_not_stored(self):
        self.assertEqual(self.refused("holiday=DEMO-404"), "DEMO-404: no such ticket, or you cannot see it")

    def test_an_unknown_kind_or_a_bad_key_is_refused(self):
        for bad in ("party=DEMO-9", "holiday", "holiday=", "holiday=demo-9", "=DEMO-9"):
            self.assertIn("holiday, vacation, sick, travel", self.refused(bad), bad)

    def test_travel_cannot_share_its_ticket_with_another_kind_as_the_type_would_be_ambiguous(self):
        self.store("holiday=DEMO-9")
        self.before = {"holiday": "DEMO-9"}
        self.assertEqual(self.refused("travel=DEMO-9"),
                         "DEMO-9 is stored for holiday: travel is logged as DEPLACEMENT, so it needs its own ticket")

    def test_travel_and_parental_leave_cannot_share_a_ticket_whichever_comes_first(self):
        for first, second in (("travel", "parental"), ("parental", "travel")):
            self.leave(**{first: "DEMO-9"})
            self.before = {first: "DEMO-9"}
            self.assertEqual(self.refused(f"{second}=DEMO-9"),
                             f"DEMO-9 is stored for {first}: travel is logged as DEPLACEMENT, so it needs its own ticket")

    def test_a_stored_value_that_is_not_a_ticket_key_stops_with_the_file_to_fix(self):
        self.leave(holiday="not a key")
        with self.assertRaises(config.ConfigError) as ctx:
            timesheet.leave_tickets()
        self.assertIn("profile.json", str(ctx.exception))


class SubmittedWeeks(TimesheetCase):
    """What passes the dry run must be writable: a submitted week takes no entry."""

    LAST_TUE, WEEK = "2026-11-10", "2026-11-09"

    def submitted(self, project="DEMO", period="11-9-2026", status="WAITING_FOR_APPROVAL"):
        self.app.approvals[(project, period)] = {"id": 1, "status": status}

    def approval_reads(self):
        return [(p["projectKey"], p["period"]) for k, p in self.app.invoked if k == "getApprobationForPeriodAndProject"]

    def test_an_entry_in_a_submitted_week_is_refused(self):
        self.submitted()
        self.assertEqual(self.refused(entry(self.LAST_TUE)),
                         ["2026-11-10 DEMO-5: the week of 2026-11-09 is already submitted for DEMO "
                          "(WAITING_FOR_APPROVAL)"])

    def test_an_approval_of_any_status_refuses(self):
        for status in ("APPROVED", "REJECTED"):
            self.submitted(status=status)
            self.assertIn(f"already submitted for DEMO ({status})", self.refused(entry(self.LAST_TUE))[0])

    def test_one_entry_in_a_submitted_week_refuses_the_whole_plan(self):
        self.submitted()
        self.assertEqual(len(self.refused(entry(MON), entry(self.LAST_TUE))), 1)

    def test_a_week_that_cannot_be_checked_is_refused_too(self):
        start = "2026-11-10 DEMO-5: could not check whether the week of 2026-11-09 is submitted for DEMO ("
        for how in ("error", "timeout", "empty", "http500", "no-answer"):
            self.app.failures.clear()
            self.app.invoked.clear()
            self.app.fail("getApprobationForPeriodAndProject", how)
            [reason] = self.refused(entry(self.LAST_TUE))
            self.assertTrue(reason.startswith(start), (how, reason))
        self.app.failures.clear()
        self.app.functions["getApprobationForPeriodAndProject"] = {"status": 500, "message": "database down"}
        self.assertIn("database down", self.refused(entry(self.LAST_TUE))[0])

    def test_one_approval_read_per_project_and_week(self):
        self.prepare(entry("2026-11-09"), entry(self.LAST_TUE), entry(MON), entry(TUE, "DEMO-7"))
        self.assertEqual(sorted(self.approval_reads()), [("DEMO", "11-16-2026"), ("DEMO", "11-9-2026")])

    def test_a_leave_ticket_is_checked_under_its_own_project(self):
        self.fake.add_ticket("OPS-9", "Leave", project="OPS")
        self.ticket("OPS-9", self.fake.issues["OPS-9"])
        self.as_shared("OPS-9")
        self.app.phases["OPS"] = self.app.phases["DEMO"]
        self.leave(holiday="OPS-9")
        self.submitted("DEMO")
        self.assertEqual(len(self.prepare(entry(self.LAST_TUE, "OPS-9")).items), 1)
        self.submitted("OPS")
        self.assertEqual(self.refused(entry(self.LAST_TUE, "OPS-9")),
                         ["2026-11-10 OPS-9: the week of 2026-11-09 is already submitted for OPS "
                          "(WAITING_FOR_APPROVAL)"])
