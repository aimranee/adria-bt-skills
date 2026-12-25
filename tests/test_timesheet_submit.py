"""Submitting a week: it cannot be taken back, so every refusal comes before the first write."""
import datetime as dt
import json

from adria_bt import timesheet
from adria_bt.jira import Jira, Partial, Refused
from adria_bt.mytime import NotSaved

from .fake_mytime import FakeMyTime
from .test_timesheet_log import FRI, MON, THU, TUE, WED, TimesheetCase

WEEK = (MON, TUE, WED, THU, FRI)
LEAD = {"nom": "Team A", "responsable": "acc-lead", "membres": ["acc-me"], "projects": ["DEMO"]}


class SubmitCase(TimesheetCase):
    def setUp(self):
        super().setUp()
        for iso in WEEK:
            self.app.add(iso, "DEMO-5", 8)

    def two_projects(self):
        self.app.entries = [e for e in self.app.entries if e["spentTimeDate"] != FRI]
        self.app.add(FRI, "OPS-1", 8)
        self.app.teams_by_project["OPS"] = [{**LEAD, "responsable": "acc-lead-2"}]

    def prepare(self, mytime=None, on=WED):
        return timesheet.prepare_submit(Jira(self.fake.client()), mytime or self.mytime(), dt.date.fromisoformat(on))

    def send(self, dry_run=False):
        mytime = self.mytime(dry_run)
        timesheet.send_submission(mytime, self.prepare(mytime), self.out.append)

    def refused(self):
        with self.assertRaises(Refused) as ctx:
            self.prepare()
        self.assertEqual(self.app.writes, [])
        return ctx.exception.reasons


class Submission(SubmitCase):
    def test_a_project_week_is_sent_to_its_team_lead_with_the_entries_as_read(self):
        prepared = self.prepare()
        self.assertEqual(prepared.lines, ["week of 2026-11-16: 40h", "DEMO: 5 entries, 40h -> reviewer Lead One"])
        [(label, function_key, payload)] = prepared.items
        self.assertEqual((label, function_key), ("DEMO week of 2026-11-16", "SaveApprobation"))
        self.assertEqual(payload, {
            "reviewer": {"id": "acc-lead", "value": "acc-lead", "label": "Lead One"}, "projectKey": "DEMO",
            "period": "11/16/2026", "status": "WAITING_FOR_APPROVAL", "imputations": self.app.entries,
            "accountId": "acc-me"})

    def test_a_week_with_a_day_under_or_over_8_hours_is_refused(self):
        self.app.entries[1]["timeSpentInHours"] = 6
        self.app.add(THU, "DEMO-7", 1)
        self.assertEqual(self.refused(), ["the week of 2026-11-16 is not full, every weekday needs exactly 8h: "
                                          "2026-11-17 6h, 2026-11-19 9h"])
        self.assertNotIn("getApprobationForPeriodAndProject", self.app.keys)

    def test_a_project_already_submitted_is_skipped_with_its_status(self):
        self.two_projects()
        self.app.approvals[("DEMO", "11-16-2026")] = {"id": 1, "status": "REJECTED"}
        prepared = self.prepare()
        self.assertEqual(prepared.lines[1], "DEMO: already submitted (REJECTED), skipped")
        self.assertEqual([label for label, _, _ in prepared.items], ["OPS week of 2026-11-16"])

    def test_an_unexpected_approval_answer_is_a_refusal_not_a_go_ahead(self):
        for body in (None, {}, {"status": 500, "message": "database down"}):
            self.app.functions["getApprobationForPeriodAndProject"] = body
            self.assertIn("unexpected answer", self.refused()[0])

    def test_exactly_one_team_lead_other_than_the_user_is_needed(self):
        for teams, reason in (
                ([], "DEMO: expected one team lead as reviewer, found 0"),
                ([LEAD, {**LEAD, "responsable": "acc-lead-2"}], "DEMO: expected one team lead as reviewer, found 2"),
                ([{**LEAD, "responsable": "acc-me"}],
                 "DEMO: you are the team lead: your own week is submitted in MyTime itself")):
            self.app.teams_by_project["DEMO"] = teams
            self.assertEqual(self.refused(), [reason])

    def test_a_lead_recorded_as_something_else_than_an_account_is_refused_with_what_to_do(self):
        """Seen live: a team whose lead is an email address."""
        self.app.teams_by_project["DEMO"] = [{**LEAD, "responsable": "lead@example.test"}]
        self.assertEqual(self.refused(), [
            "DEMO: MyTime gives no account for the team lead it records (lead@example.test), so there is no "
            "reviewer to send to: submit this week in MyTime itself, or ask for the team's lead to be corrected"])

    def test_two_teams_with_the_same_lead_are_one_reviewer(self):
        self.app.teams_by_project["DEMO"] = [LEAD, {**LEAD, "nom": "Team B"}]
        self.assertEqual(len(self.prepare().items), 1)

    def test_one_refused_project_refuses_the_whole_week_before_any_write(self):
        self.two_projects()
        self.app.teams_by_project["OPS"] = []
        self.assertEqual(self.refused(), ["OPS: expected one team lead as reviewer, found 0"])

    def test_the_two_reads_of_the_week_must_agree(self):
        for rows in ([], self.app.entries[:4], self.app.entries + self.app.entries[:1]):
            self.app.functions["getUSerImputationsByprojectAndDates"] = rows
            self.assertIn("MyTime's two reads of the week disagree", self.refused()[0])

    def test_rows_of_another_day_or_ticket_are_not_submitted_even_when_count_and_hours_match(self):
        for change in ({"spentTimeDate": "2026-11-09"}, {"issueKey": "DEMO-7"}, {"spentTimeDate": None}):
            rows = [dict(e) for e in self.app.entries]
            rows[0].update(change)
            self.app.functions["getUSerImputationsByprojectAndDates"] = rows
            self.assertIn("MyTime's two reads of the week disagree", self.refused()[0], change)

    def test_the_fingerprinted_bytes_change_with_what_would_be_sent_and_not_with_the_read_order(self):
        first = timesheet.submission_bytes(self.prepare())
        self.app.entries.reverse()
        self.assertEqual(timesheet.submission_bytes(self.prepare()), first)
        self.app.entries[0]["description"] = "edited since"
        self.assertNotEqual(timesheet.submission_bytes(self.prepare()), first)
        self.app.entries[0]["description"] = "work"
        self.app.teams_by_project["DEMO"] = [{**LEAD, "responsable": "acc-lead-2"}]
        self.assertNotEqual(timesheet.submission_bytes(self.prepare()), first)


class Sending(SubmitCase):
    def test_one_approval_per_project_each_read_back(self):
        self.two_projects()
        self.send()
        self.assertEqual([p["projectKey"] for _, p in self.app.writes], ["DEMO", "OPS"])
        self.assertEqual(self.out, ["submitted DEMO week of 2026-11-16: status WAITING_FOR_APPROVAL",
                                    "submitted OPS week of 2026-11-16: status WAITING_FOR_APPROVAL"])

    def test_a_dry_run_prints_the_full_payload_and_only_reads(self):
        self.send(dry_run=True)
        self.assertEqual(self.app.writes, [])
        [line] = self.out
        self.assertTrue(line.startswith("DRY-RUN SaveApprobation contextToken=<redacted> "))
        self.assertEqual(json.loads(line.split("<redacted> ", 1)[1]), self.prepare().items[0][2])
        self.assertNotIn("context-token", line)

    def test_a_failure_after_a_success_says_what_was_and_was_not_submitted(self):
        self.two_projects()
        self.app.fail("SaveApprobation", "rejected", on=2)
        with self.assertRaises(Partial) as ctx:
            self.send()
        self.assertEqual(ctx.exception.written, ["submitted DEMO week of 2026-11-16: status WAITING_FOR_APPROVAL",
                                                 "not written: OPS week of 2026-11-16"])

    def test_a_refused_first_submission_means_nothing_was_submitted(self):
        self.app.fail("SaveApprobation", "rejected")
        with self.assertRaises(NotSaved) as ctx:
            self.send()
        self.assertIn("nothing written", str(ctx.exception))

    def test_an_answer_the_read_back_does_not_confirm_is_unknown(self):
        self.two_projects()
        for answer in ({"id": 1}, None, {"status": 500, "message": "boom"}):
            self.app.invoked.clear()
            self.app.functions["SaveApprobation"] = answer
            with self.assertRaises(Partial) as ctx:
                self.send()
            self.assertEqual(ctx.exception.written, ["sent, outcome unknown: DEMO week of 2026-11-16",
                                                     "not sent: OPS week of 2026-11-16"], repr(answer))
            self.assertEqual(len(self.app.writes), 1)
