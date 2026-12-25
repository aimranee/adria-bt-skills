import datetime as dt
import json
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import config
from adria_bt.http import ApiError
from adria_bt.jira import Refused
from adria_bt.mytime import (MyTime, MyTimeError, NotSaved, date_dashes, date_padded, date_slashes)

from .fake_mytime import CONSTANTS, TOKEN_PATH, FakeMyTime

MONDAY, SUNDAY = dt.date(2026, 3, 2), dt.date(2026, 3, 8)
READS = {"getTeams", "getUserImputationsGroupedBy", "getPhasesOptions", "getPhaseDefaultValue",
         "getApprobationForPeriodAndProject", "getUserTeamsByProject", "getReviewerUserInfo",
         "getUSerImputationsByprojectAndDates"}

TEAMS = [{"teamId": 1, "nom": "Team A", "responsable": "acc-lead", "membres": ["acc-me", "acc-x"],
          "projects": ["DEMO"]}]


class ReadOnlyClient(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMyTime()
        self.fake.functions["getTeams"] = TEAMS
        self.mytime = MyTime(self.fake.client(), CONSTANTS)

    def test_teams_come_back_as_the_app_returns_them(self):
        self.assertEqual(self.mytime.teams(), TEAMS)
        self.assertEqual(self.fake.invoked, [("getTeams", {})])

    def test_the_context_token_is_fetched_once(self):
        self.mytime.teams()
        self.mytime.teams()
        self.assertEqual([p for _, p, _ in self.fake.calls].count(TOKEN_PATH), 1)

    def test_only_the_functions_the_cli_uses_are_allowed_and_the_rest_is_refused_before_anything_is_sent(self):
        for key in ("is", "issueInvoice", "getAndDeleteAll", "get/../deleteTeam", "GetTeams", "getTeams ", "getTeam",
                    "isTeamLead", "getUserImputations", "saveImputation", "deleteTeam", "submitTimesheet", "", "Get",
                    "setTeam", "createEntry", 123, None, b"getTeams", ["getTeams"], 1.5):
            with self.assertRaises(Refused, msg=repr(key)):
                self.mytime.call(key, {})
        self.assertEqual(self.fake.calls, [], "a refused call must not even fetch the token")

    def test_the_read_allowlist_is_exactly_the_reads_the_cli_uses(self):
        self.assertEqual(set(MyTime.READ_FUNCTIONS), READS)

    def test_the_read_path_refuses_both_writes_before_anything_is_sent(self):
        for key in ("SaveImputation", "SaveApprobation"):
            with self.assertRaises(Refused):
                self.mytime.call(key, {})
        self.assertEqual(self.fake.calls, [])

    def test_an_app_error_is_reported_with_the_function_name(self):
        with mock.patch.object(MyTime, "READ_FUNCTIONS", frozenset({"getNothing"})), \
                self.assertRaises(MyTimeError) as ctx:
            self.mytime.call("getNothing", {})
        self.assertIn("getNothing", str(ctx.exception))

    def test_the_managers_group_comes_from_the_constants(self):
        self.assertEqual(self.mytime.managers_group, "demo-managers")


class DateFormats(unittest.TestCase):
    """Three formats, one per resolver family; a single-digit month and day is where they differ."""

    def test_the_week_read_pads_month_and_day(self):
        self.assertEqual(date_padded(dt.date(2026, 3, 2)), "03/02/2026")

    def test_the_approval_period_is_unpadded_with_dashes(self):
        self.assertEqual(date_dashes(dt.date(2026, 3, 2)), "3-2-2026")

    def test_the_submission_dates_are_unpadded_with_slashes(self):
        self.assertEqual(date_slashes(dt.date(2026, 3, 2)), "3/2/2026")


class Writes(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMyTime()
        self.lines = []
        self.mytime = MyTime(self.fake.client(), CONSTANTS, out=self.lines.append)
        self.entry = {"spentTimeDate": "2026-03-02", "issue": {"key": "DEMO-5"}, "timeSpentInHours": 8,
                      "type": {"value": "NORMAL"}, "description": "work"}

    def test_the_write_allowlist_is_exactly_the_two_writes(self):
        self.assertEqual(set(MyTime.WRITE_FUNCTIONS), {"SaveImputation", "SaveApprobation"})

    def test_the_write_path_refuses_everything_else_before_anything_is_sent(self):
        for key in sorted(READS) + ["SaveMultipleImputations", "getUserTimeSpentByDate", "saveImputation",
                                    "SaveImputation ", "DeleteImputation", "", None, ["SaveImputation"]]:
            with self.assertRaises(Refused, msg=repr(key)):
                self.mytime.write(key, {})
        self.assertEqual(self.fake.calls, [], "a refused write must not even fetch the token")

    def test_a_write_reaches_the_app_and_returns_its_answer(self):
        answer = self.mytime.write("SaveImputation", self.entry)
        self.assertEqual(answer["issueKey"], "DEMO-5")
        self.assertEqual(self.fake.writes, [("SaveImputation", self.entry)])

    def test_a_dry_run_prints_the_call_and_sends_nothing(self):
        mytime = MyTime(self.fake.client(), CONSTANTS, dry_run=True, out=self.lines.append)
        self.assertIsNone(mytime.write("SaveImputation", {"description": "work"}))
        self.assertEqual(self.lines, ['DRY-RUN SaveImputation contextToken=<redacted> {"description": "work"}'])
        self.assertEqual(self.fake.calls, [])

    def test_a_dry_run_still_refuses_a_function_that_is_not_a_write(self):
        mytime = MyTime(self.fake.client(), CONSTANTS, dry_run=True, out=self.lines.append)
        with self.assertRaises(Refused):
            mytime.write("SaveMultipleImputations", {})
        self.assertEqual(self.lines, [])

    def test_an_answer_that_says_no_means_the_write_was_not_carried_out(self):
        self.fake.fail("SaveImputation", "rejected")
        with self.assertRaises(NotSaved) as ctx:
            self.mytime.write("SaveImputation", self.entry)
        self.assertIn("ERR-IMP-ADD", str(ctx.exception))

    def test_any_other_failure_leaves_the_outcome_unknown(self):
        for how in ("error", "timeout", "empty", "http500", "no-answer"):
            fake = FakeMyTime()
            fake.fail("SaveImputation", how)
            with self.assertRaises((MyTimeError, ApiError), msg=how) as ctx:
                MyTime(fake.client(), CONSTANTS).write("SaveImputation", self.entry)
            self.assertNotIsInstance(ctx.exception, NotSaved, how)


class EntryReads(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMyTime()
        self.fake.add("2026-03-03", "DEMO-6", 3, "REMOTE", "second")
        self.fake.add("2026-03-02", "DEMO-5", 8, description="first")
        self.mytime = MyTime(self.fake.client(), CONSTANTS)

    def read(self):
        return self.mytime.entries(MONDAY, SUNDAY)

    def test_entries_come_back_flat_in_date_order(self):
        self.assertEqual(self.read(), [
            {"date": "2026-03-02", "ticket": "DEMO-5", "hours": 8, "type": "NORMAL", "description": "first",
             "status": "Draft"},
            {"date": "2026-03-03", "ticket": "DEMO-6", "hours": 3, "type": "REMOTE", "description": "second",
             "status": "Draft"}])
        self.assertEqual(self.fake.invoked[0][1]["startDate"], "03/02/2026")
        self.assertEqual(self.fake.invoked[0][1]["endDate"], "03/08/2026")

    def test_a_range_that_times_out_is_read_again_one_day_at_a_time(self):
        self.fake.ranges_time_out = True
        self.assertEqual([e["ticket"] for e in self.read()], ["DEMO-5", "DEMO-6"])
        self.assertEqual(len(self.fake.invoked), 1 + 7)

    def test_the_timeout_is_recognised_even_when_the_error_text_is_long(self):
        long = [{"message": "x" * 1000, "extensions": {"errorType": "FUNCTION_TIME_OUT"}}]
        first = [True]
        answer = self.fake._failed

        def failed(how):
            return self.fake._invocation_failed(long) if how == "timeout" and first.pop() else answer(how)
        with mock.patch.object(self.fake, "_failed", failed):
            self.fake.fail("getUserImputationsGroupedBy", "timeout")
            self.assertEqual(len(self.read()), 2)

    def test_another_error_is_not_retried(self):
        self.fake.fail("getUserImputationsGroupedBy", "error")
        with self.assertRaises(MyTimeError):
            self.read()
        self.assertEqual(len(self.fake.invoked), 1)

    def test_a_single_day_that_times_out_is_read_once_more(self):
        """Seen live: the app's first answer can run out of time even for one day."""
        self.fake.fail("getUserImputationsGroupedBy", "timeout")
        self.assertEqual(len(self.mytime.entries(MONDAY, MONDAY)), 1)
        self.assertEqual(len(self.fake.invoked), 2)

    def test_a_day_that_times_out_twice_is_an_error(self):
        for call in (1, 2):
            self.fake.fail("getUserImputationsGroupedBy", "timeout", on=call)
        with self.assertRaises(MyTimeError):
            self.mytime.entries(MONDAY, MONDAY)
        self.assertEqual(len(self.fake.invoked), 2)

    def test_an_answer_that_is_not_the_expected_shape_is_an_error_not_an_empty_week(self):
        for body in (None, {}, {"status": 500, "message": "boom"}, [], {"ResponseData": "no"},
                     {"ResponseData": {"DEMO-5": {}}},
                     {"ResponseData": {"DEMO-5": {"Data": {"imputations": [
                         {"issueKey": "DEMO-5", "spentTimeDate": "03/02/2026", "timeSpentInHours": 8}]}}}}):
            self.fake.functions["getUserImputationsGroupedBy"] = body
            with self.assertRaises(MyTimeError, msg=repr(body)):
                self.read()

    def test_an_entry_outside_the_asked_days_is_not_counted(self):
        self.fake.functions["getUserImputationsGroupedBy"] = {"ResponseData": {"DEMO-5": {"Data": {"imputations": [
            {"issueKey": "DEMO-5", "spentTimeDate": "2026-02-27", "timeSpentInHours": 8}]}}}}
        self.assertEqual(self.read(), [])


class ApprovalRead(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMyTime()
        self.mytime = MyTime(self.fake.client(), CONSTANTS)

    def read(self):
        return self.mytime.approval("DEMO", MONDAY, "acc-me")

    def test_the_known_not_found_answer_means_not_submitted(self):
        self.assertIsNone(self.read())
        self.assertEqual(self.fake.invoked[0][1], {"projectKey": "DEMO", "period": "3-2-2026", "accountId": "acc-me"})

    def test_an_approval_gives_its_status(self):
        self.fake.approvals[("DEMO", "3-2-2026")] = {"id": 1, "status": "WAITING_FOR_APPROVAL"}
        self.assertEqual(self.read(), "WAITING_FOR_APPROVAL")

    def test_anything_else_is_a_refusal_never_not_submitted(self):
        for body in (None, {}, [], "no", {"status": 500, "message": "database down"}, {"status": 500},
                     {"status": 404, "message": "Approbation not found"}, {"id": 1}, {"id": 1, "status": ""},
                     {"error": "nope"}):
            self.fake.functions["getApprobationForPeriodAndProject"] = body
            with self.assertRaises(Refused, msg=repr(body)):
                self.read()


class ContextTokenInErrors(unittest.TestCase):
    """The token the app issues is a credential: no error may quote it."""

    SECRET = "invented-context-value-123"

    def error_of(self, token_answer=None, app_answer=None):
        fake = FakeMyTime()
        real = fake.handle

        def handle(method, path, body):
            if path == TOKEN_PATH:
                return token_answer or (200, json.dumps({"token": self.SECRET}).encode())
            return app_answer
        with mock.patch.object(fake, "handle", handle), self.assertRaises((ApiError, MyTimeError)) as ctx:
            MyTime(fake.client(), CONSTANTS).call("getTeams", {})
        return ctx.exception

    def test_an_answer_of_the_token_endpoint_is_never_quoted(self):
        body = f"<html>token={self.SECRET}</html>".encode()
        for status in (200, 401, 500):
            error = self.error_of(token_answer=(status, body))
            self.assertNotIn("invented", str(error), status)
            self.assertIn("the answer was not understood", str(error))
            self.assertEqual(error.status, status, "the status still says what happened")

    def test_the_token_is_removed_from_what_the_app_call_quotes(self):
        echoes = [(500, f"bad request {'x' * 280} {self.SECRET}".encode()),
                  (200, f"<html>{self.SECRET}</html>".encode()),
                  (200, json.dumps({"errors": [{"message": f"{'x' * 270} {self.SECRET}"}]}).encode()),
                  (200, json.dumps({"data": {"invokeExtension": {"success": False, "errors": [
                      {"message": f"expired {self.SECRET}"}]}}}).encode())]
        for answer in echoes:
            self.assertNotIn("invented", str(self.error_of(app_answer=answer)), answer)


    def echoed(self, body, use):
        """What `use(mytime)` raises when the app's answer to it holds the token."""
        fake = FakeMyTime()

        def handle(method, path, sent):
            if path == TOKEN_PATH:
                return 200, json.dumps({"token": self.SECRET}).encode()
            answer = {"data": {"invokeExtension": {"success": True, "response": {"body": body}}}}
            return 200, json.dumps(answer).encode()
        with mock.patch.object(fake, "handle", handle), \
                self.assertRaises((ApiError, MyTimeError, Refused)) as ctx:
            use(MyTime(fake.client(), CONSTANTS))
        return str(ctx.exception)

    def test_the_token_is_removed_from_the_apps_own_answers(self):
        def write(mytime):
            mytime.write("SaveImputation", {})
        long = "x" * 270 + " " + self.SECRET  # across the cut of the quoted text
        for body, use in (
                ({"error": True, "message": f"ERR-IMP-ADD: {self.SECRET}"}, write),
                ({"error": self.SECRET}, write),
                ({"status": 500, "message": long}, write),
                ({"echo": self.SECRET}, lambda m: m.default_phase("DEMO-5")),
                (self.SECRET, lambda m: m.phases("DEMO")),
                ({"status": 500, "message": f"down {self.SECRET}"}, lambda m: m.approval("DEMO", MONDAY, "acc-me")),
                ({"echo": long}, lambda m: m.entries(MONDAY, MONDAY)),
                ({"echo": self.SECRET}, lambda m: m.teams_of("acc-me", "DEMO")),
                ({"echo": self.SECRET}, lambda m: m.reviewer("acc-lead")),
                ({"echo": self.SECRET}, lambda m: m.project_imputations("acc-me", "DEMO", MONDAY, SUNDAY))):
            said = self.echoed(body, use)
            self.assertNotIn("invented", said, body)


class SiteConstants(unittest.TestCase):
    def test_site_json_holds_every_mytime_constant(self):
        mytime = config.site()["mytime"]
        for key in ("cloudId", "environmentId", "appId", "workspaceId", "moduleKey", "managersGroup"):
            self.assertTrue(mytime.get(key), key)

    def test_the_constants_appear_nowhere_else_in_the_repository(self):
        values = [v for k, v in config.site()["mytime"].items() if k != "managersGroup"] + \
                 [config.site()["mytime"]["managersGroup"]]
        for path in config.ROOT.rglob("*"):
            relative = path.relative_to(config.ROOT)
            if (not path.is_file() or path.suffix in (".pyc", ".zip") or relative.parts[0] in (".git", ".scratch")
                    or relative == Path("config/site.json")):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for value in values:
                self.assertNotIn(value, text, f"{value} found in {relative}")
