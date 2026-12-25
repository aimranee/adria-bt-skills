"""The week view and the holiday list, at the module level."""
import datetime as dt
import json
import re
import unittest

from adria_bt import config, timesheet
from adria_bt.jira import Jira
from adria_bt.mytime import MyTime

from .fake_jira import FakeJira
from .fake_mytime import CONSTANTS

# The week of Monday 2026-11-16; Wednesday 18 is Independence Day.
MON, TUE, WED, THU, FRI = ("2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20")


def day(iso):
    return dt.date.fromisoformat(iso)


class WeekView(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.mytime = self.fake.mytime
        self.mytime.add(MON, "DEMO-5", 8, description="build")
        self.mytime.add(TUE, "DEMO-5", 4)
        self.mytime.add(TUE, "DEMO-7", 2, "REMOTE")

    def view(self, weeks=1, until=WED):
        return timesheet.week_view(Jira(self.fake.client()), MyTime(self.fake.client(), CONSTANTS), weeks, day(until))

    def test_each_weekday_has_its_entries_total_and_missing_hours_up_to_the_until_date(self):
        days = self.view()["weeks"][0]["days"]
        self.assertEqual([(d["date"], d["hours"], d["gap"]) for d in days],
                         [(MON, 8, 0), (TUE, 6, 2), (WED, 0, 8), (THU, 0, 0), (FRI, 0, 0)])
        self.assertEqual([(e["ticket"], e["hours"], e["type"]) for e in days[1]["entries"]],
                         [("DEMO-5", 4, "NORMAL"), ("DEMO-7", 2, "REMOTE")])

    def test_a_holiday_is_tagged_and_still_a_gap(self):
        view = self.view()
        self.assertEqual(view["weeks"][0]["days"][2]["holiday"], "Independence Day")
        self.assertEqual(view["gaps"], [{"date": TUE, "missing": 2, "holiday": None},
                                        {"date": WED, "missing": 8, "holiday": "Independence Day"}])

    def test_the_weeks_end_with_the_one_holding_until_oldest_first(self):
        view = self.view(weeks=2)
        self.assertEqual([w["monday"] for w in view["weeks"]], ["2026-11-09", MON])
        self.assertEqual([g["date"] for g in view["gaps"]][:5],
                         ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"])

    def test_a_day_over_8_hours_is_shown_as_it_is(self):
        self.mytime.add(MON, "DEMO-7", 3)
        monday = self.view()["weeks"][0]["days"][0]
        self.assertEqual((monday["hours"], monday["gap"]), (11, 0))

    def test_a_weekend_day_is_listed_only_when_it_has_entries_and_is_never_a_gap(self):
        self.assertEqual(len(self.view(until="2026-11-22")["weeks"][0]["days"]), 5)
        self.mytime.add("2026-11-21", "DEMO-5", 2)
        days = self.view(until="2026-11-22")["weeks"][0]["days"]
        self.assertEqual((days[5]["date"], days[5]["hours"], days[5]["gap"]), ("2026-11-21", 2, 0))

    def test_each_project_of_the_week_says_whether_it_is_submitted(self):
        self.mytime.add(THU, "OPS-1", 8)
        self.mytime.approvals[("OPS", "11-16-2026")] = {"id": 3, "status": "WAITING_FOR_APPROVAL"}
        self.assertEqual(self.view()["weeks"][0]["projects"],
                         [{"key": "DEMO", "submitted": False, "status": None, "problem": None},
                          {"key": "OPS", "submitted": True, "status": "WAITING_FOR_APPROVAL", "problem": None}])

    def test_an_unexpected_approval_answer_is_shown_as_unknown_not_as_not_submitted(self):
        self.mytime.functions["getApprobationForPeriodAndProject"] = {"status": 500, "message": "database down"}
        project = self.view()["weeks"][0]["projects"][0]
        self.assertIsNone(project["submitted"])
        self.assertIn("database down", project["problem"])

    def test_the_view_writes_nothing(self):
        self.view(weeks=2)
        self.assertEqual(self.mytime.writes, [])
        self.assertEqual(self.fake.writes, [])

    def test_the_text_shows_days_entries_approvals_and_gaps(self):
        self.assertEqual(timesheet.render_weeks(self.view()).splitlines(), [
            "week of 2026-11-16",
            "  2026-11-16 Mon 8h",
            "      DEMO-5 8h In Office | build",
            "  2026-11-17 Tue 6h  GAP 2h",
            "      DEMO-5 4h In Office | work",
            "      DEMO-7 2h Remote | work",
            "  2026-11-18 Wed 0h  GAP 8h  [holiday: Independence Day]",
            "  2026-11-19 Thu 0h",
            "  2026-11-20 Fri 0h",
            "  total 14h",
            "  DEMO: not submitted",
            "gaps up to 2026-11-18: 2026-11-17 2h, 2026-11-18 8h"])

    def test_a_type_the_cli_has_no_label_for_is_shown_as_mytime_sends_it(self):
        self.mytime.entries = []
        self.mytime.add(MON, "DEMO-5", 8, "SOMETHING_NEW")
        self.assertIn("      DEMO-5 8h SOMETHING_NEW | work", timesheet.render_weeks(self.view()).splitlines())

    def test_the_text_of_a_full_submitted_week_and_of_an_empty_one(self):
        self.mytime.entries = []
        for iso in (MON, TUE, WED, THU, FRI):
            self.mytime.add(iso, "DEMO-5", 8)
        self.mytime.approvals[("DEMO", "11-16-2026")] = {"id": 3, "status": "WAITING_FOR_APPROVAL"}
        lines = timesheet.render_weeks(self.view(until=FRI)).splitlines()
        self.assertEqual(lines[-2:], ["  DEMO: submitted, status WAITING_FOR_APPROVAL", "no gaps up to 2026-11-20"])
        self.mytime.entries = []
        self.assertIn("  nothing logged, so no project to submit",
                      timesheet.render_weeks(self.view(until=FRI)).splitlines())


class Holidays(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((config.ROOT / "config" / "holidays.json").read_text(encoding="utf-8"))

    def test_every_entry_but_the_note_is_a_date_with_a_label(self):
        self.assertIn("_note", self.data)
        for key, label in self.data.items():
            if key != "_note":
                self.assertEqual(dt.date.fromisoformat(key).isoformat(), key)
                self.assertTrue(label.strip())

    def test_no_ticket_key_is_committed_with_them(self):
        self.assertNotRegex(json.dumps(self.data), r"\b[A-Z][A-Z0-9]+-\d+\b")

    def test_the_note_is_not_a_holiday(self):
        self.assertNotIn("_note", timesheet.holidays())
        self.assertEqual(timesheet.holidays()["2026-11-18"], "Independence Day")
