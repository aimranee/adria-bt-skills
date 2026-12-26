import contextlib
import copy
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import commands, config
from adria_bt.jira import Jira

from .fake_jira import ME, PROJECT, FakeJira, _issue


class SetupReads(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client())

    def test_project_keys_are_read_across_pages(self):
        self.fake.projects = ["AAA", "BBB", "CCC", "DDD", "EEE"]
        self.fake.project_page = 2
        self.assertEqual(self.jira.project_keys(), {"AAA", "BBB", "CCC", "DDD", "EEE"})

    def test_sprint_field_is_the_greenhopper_one(self):
        self.assertEqual(self.jira.sprint_field_id(), "customfield_1")
        self.fake.fields = [{"id": "summary", "schema": {"type": "string"}}]
        self.assertIsNone(self.jira.sprint_field_id())

    def test_statuses_are_the_union_over_standard_ticket_types(self):
        names = [(s["name"], s["category"]) for s in self.jira.project_statuses("DEMO")]
        self.assertEqual(names, [("To Do", "new"), ("In Progress", "indeterminate"),
                                 ("Validation", "indeterminate"), ("Done", "done")])

    def test_groups_of_an_account(self):
        self.assertEqual(self.jira.groups_of(ME), ["demo-devs"])
        self.assertEqual(self.jira.groups_of("acc-nobody"), [])

    def test_uses_sprints_when_the_project_has_open_sprints(self):
        self.assertTrue(self.jira.uses_sprints("DEMO", "customfield_1"))
        self.fake.sprints = []
        self.assertFalse(self.jira.uses_sprints("DEMO", "customfield_1"))
        self.assertFalse(self.jira.uses_sprints("DEMO", None))

    def test_a_project_where_the_sprint_search_fails_does_not_use_sprints(self):
        self.fake.sprint_search_fails = True
        self.assertFalse(self.jira.uses_sprints("DEMO", "customfield_1"))

    def test_recent_summaries_mine_or_the_projects(self):
        self.fake.my_titles, self.fake.project_titles = ["mine"], ["theirs", "more"]
        self.assertEqual(self.jira.recent_summaries("DEMO", mine=True), ["mine"])
        self.assertEqual(self.jira.recent_summaries("DEMO", mine=False), ["theirs", "more"])

    def test_open_epics(self):
        self.assertEqual(self.jira.open_epics("DEMO"), [("DEMO-1", "Demo-App epic")])


class TicketsByKey(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.fake.add_ticket("DEMO-10", "Demo-App: one", parent="DEMO-1")
        self.fake.add_ticket("DEMO-11", "Demo-App: two", parent="DEMO-1")
        self.jira = Jira(self.fake.client())

    def keys(self, found):
        return [t["key"] for t in found]

    def test_one_search_returns_the_tickets_with_their_epic(self):
        found = self.jira.tickets(["DEMO-10", "DEMO-11"])
        self.assertEqual(self.keys(found), ["DEMO-10", "DEMO-11"])
        self.assertEqual(found[0]["fields"]["parent"]["key"], "DEMO-1")
        self.assertEqual(len([c for c in self.fake.calls if c[1] == "/rest/api/3/search/jql"]), 1)

    def test_one_missing_key_falls_back_to_reading_each_key_and_skips_it(self):
        found = self.jira.tickets(["DEMO-10", "DEMO-999", "DEMO-11"])
        self.assertEqual(self.keys(found), ["DEMO-10", "DEMO-11"])

    def test_keys_are_searched_in_batches(self):
        for i in range(120, 175):
            self.fake.add_ticket(f"DEMO-{i}", f"Demo-App: t{i}")
        found = self.jira.tickets([f"DEMO-{i}" for i in range(120, 175)])
        self.assertEqual(len(found), 55)
        self.assertEqual(len([c for c in self.fake.calls if c[1] == "/rest/api/3/search/jql"]), 2)

    def test_no_keys_sends_nothing(self):
        self.assertEqual(self.jira.tickets([]), [])
        self.assertEqual(self.fake.calls, [])


class TicketMine(unittest.TestCase):
    """`adria ticket mine` says on a ticket's line which of its blockers are still open."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ADRIA_BT_HOME"] = str(Path(tmp.name) / "home")
        self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")
        self.fake = FakeJira()
        self.fake.issues = {}
        patcher = mock.patch.object(commands, "_jira", lambda dry_run=False: Jira(self.fake.client()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure(self, **stages):
        cfg = copy.deepcopy(PROJECT)
        cfg["stages"].update(stages)
        config.write_json(config.home() / "projects" / "DEMO.json", cfg)

    def ticket(self, key, status="To Do", assignee=ME, blocked_by=(), blocks=()):
        self.fake.issues[key] = _issue(status=status, assignee=assignee, summary=f"Demo-App: {key}")
        self.fake.issues[key]["fields"]["issuelinks"] = (
            [{"type": {"name": "Blocks"}, "inwardIssue": {"key": k}} for k in blocked_by]
            + [{"type": {"name": "Blocks"}, "outwardIssue": {"key": k}} for k in blocks])

    def lines(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(commands.main(["ticket", "mine"]), 0, out.getvalue())
        return {line.split()[0]: line for line in out.getvalue().splitlines()[:-1]}

    def test_an_open_blocker_is_named_on_the_line_of_the_ticket_it_blocks(self):
        self.configure()
        self.ticket("DEMO-12", blocks=["DEMO-13"])
        self.ticket("DEMO-13", blocked_by=["DEMO-12"])
        lines = self.lines()
        self.assertEqual(lines["DEMO-13"],
                         "DEMO-13     To Do         Story       Demo-App: DEMO-13  (blocked by DEMO-12)")
        self.assertEqual(lines["DEMO-12"], "DEMO-12     To Do         Story       Demo-App: DEMO-12")
        [(_, path, body)] = self.fake.calls
        self.assertEqual(path, "/rest/api/3/search/jql")
        self.assertIn("issuelinks", body["fields"])

    def test_a_title_stays_on_its_line_in_ticket_mine_and_ticket_get(self):
        self.ticket("DEMO-12")
        self.fake.issues["DEMO-12"]["fields"]["summary"] = "Demo-App: Add\u2028it\x1b[2K\u202e now"
        self.assertEqual(self.lines()["DEMO-12"],
                         "DEMO-12     To Do         Story       Demo-App: Add it [2K now")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(commands.main(["ticket", "get", "DEMO-12"]), 0, out.getvalue())
        self.assertEqual(out.getvalue().split("\n")[0], "DEMO-12 [Story] Demo-App: Add it [2K now")

    def test_every_open_blocker_is_named_and_a_done_one_is_not(self):
        self.configure()
        self.ticket("DEMO-12", status="In Progress", assignee="acc-other")
        self.ticket("DEMO-14", status="Validation", assignee="acc-other")
        self.ticket("DEMO-15", status="Done")
        self.ticket("DEMO-13", blocked_by=["DEMO-12", "DEMO-15", "DEMO-14"])
        self.assertTrue(self.lines()["DEMO-13"].endswith("  (blocked by DEMO-12, DEMO-14)"))
        self.ticket("DEMO-13", blocked_by=["DEMO-15"])
        self.assertTrue(self.lines()["DEMO-13"].endswith("Demo-App: DEMO-13"))

    def test_done_is_the_projects_done_stage_not_any_done_status(self):
        self.fake.workflow.append({"name": "Cancelled", "statusCategory": {"key": "done"}})
        self.ticket("DEMO-12", status="Cancelled")
        self.ticket("DEMO-13", blocked_by=["DEMO-12"])
        self.configure()
        self.assertIn("(blocked by DEMO-12)", self.lines()["DEMO-13"])
        self.configure(done="cancelled")
        self.assertNotIn("blocked", self.lines()["DEMO-13"])

    def test_without_a_project_config_the_status_category_decides(self):
        self.ticket("DEMO-12", status="Validation", assignee="acc-other")
        self.ticket("DEMO-14", status="Done")
        self.ticket("DEMO-13", blocked_by=["DEMO-12", "DEMO-14"])
        self.assertTrue(self.lines()["DEMO-13"].endswith("  (blocked by DEMO-12)"))

    def test_a_link_that_gives_no_status_is_left_out_and_other_link_types_too(self):
        self.ticket("DEMO-12")
        self.ticket("DEMO-13", blocked_by=["DEMO-999"])   # not readable: the fake sends no status for it
        self.fake.issues["DEMO-13"]["fields"]["issuelinks"].append(
            {"type": {"name": "Relates"}, "inwardIssue": {"key": "DEMO-12"}})
        self.assertNotIn("blocked", self.lines()["DEMO-13"])
