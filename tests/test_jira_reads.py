import unittest

from adria_bt.jira import Jira

from .fake_jira import ME, FakeJira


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
