import copy
import unittest

from adria_bt.jira import Jira, Refused

from .fake_jira import ME, PROJECT, FakeJira


def plan(*tickets, **extra):
    return {"module": "Demo-App", "tickets": list(tickets), **extra}


def ticket(ref, blocked_by=(), kind="Story", summary=None, description="## What\nDo it.\n\n- [ ] works"):
    return {"ref": ref, "type": kind, "summary": summary or f"Do {ref}", "description": description,
            "blockedBy": list(blocked_by)}


class CreateTickets(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.lines = []
        self.jira = Jira(self.fake.client(), out=self.lines.append)

    def refused(self, the_plan, text):
        with self.assertRaises(Refused) as ctx:
            self.jira.create_tickets(PROJECT, the_plan)
        self.assertIn(text, str(ctx.exception))
        self.assertEqual(self.fake.writes, [], "a refused plan must write nothing")

    def test_creates_blockers_first_under_the_epic_in_the_active_sprint(self):
        created = self.jira.create_tickets(PROJECT, plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(created, [("api", "DEMO-100"), ("ui", "DEMO-101")])
        creates = [b["fields"] for _, p, b in self.fake.writes if p == "/rest/api/3/issue"]
        self.assertEqual([f["summary"] for f in creates], ["Demo-App: Do api", "Demo-App: Do ui"])
        for f in creates:
            self.assertEqual(f["parent"], {"key": "DEMO-1"})
            self.assertEqual(f["assignee"], {"accountId": ME})
            self.assertEqual(f["customfield_1"], 7)
            self.assertEqual(f["description"]["type"], "doc")

    def test_links_put_the_blocker_inward(self):
        self.jira.create_tickets(PROJECT, plan(ticket("ui", ["api", "DEMO-5"]), ticket("api")))
        links = [b for _, p, b in self.fake.writes if p == "/rest/api/3/issueLink"]
        self.assertEqual([(l["inwardIssue"]["key"], l["outwardIssue"]["key"]) for l in links],
                         [("DEMO-100", "DEMO-101"), ("DEMO-5", "DEMO-101")])

    def test_dry_run_validates_and_writes_nothing(self):
        jira = Jira(self.fake.client(), dry_run=True, out=self.lines.append)
        created = jira.create_tickets(PROJECT, plan(ticket("ui", ["api"]), ticket("api")))
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(created, [("api", "<api>"), ("ui", "<ui>")])
        self.assertEqual(sum(l.startswith("DRY-RUN POST") for l in self.lines), 3)

    def test_plan_sprint_overrides_and_none_skips(self):
        self.jira.create_tickets(PROJECT, plan(ticket("a"), sprint=9))
        self.jira.create_tickets(PROJECT, plan(ticket("b"), sprint="none"))
        fields = [b["fields"] for _, p, b in self.fake.writes if p == "/rest/api/3/issue"]
        self.assertEqual(fields[0]["customfield_1"], 9)
        self.assertNotIn("customfield_1", fields[1])

    def test_project_without_sprints_sets_no_sprint(self):
        cfg = dict(copy.deepcopy(PROJECT), sprintField=None)
        self.jira.create_tickets(cfg, plan(ticket("a")))
        self.assertNotIn("customfield_1", self.fake.writes[0][2]["fields"])

    def test_refuses_epics_and_subtasks(self):
        self.refused(plan(ticket("a", kind="Epic")), "is not one of")
        cfg = dict(copy.deepcopy(PROJECT), ticketTypes=["Story", "Epic", "Sub-task"])
        for kind in ("Epic", "Sub-task"):
            with self.assertRaises(Refused) as ctx:
                self.jira.create_tickets(cfg, plan(ticket("a", kind=kind)))
            self.assertIn("epic or sub-task", str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_refuses_bad_plans(self):
        self.refused({"module": "Nope", "tickets": [ticket("a")]}, "is not configured")
        self.refused(plan(), "no tickets")
        self.refused(plan(ticket("a"), ticket("a")), "unique ref")
        self.refused(plan(ticket("a", summary="Demo-App: Do a")), "must not repeat the prefix")
        self.refused(plan(ticket("a", summary="x" * 250)), "longer than")
        self.refused(plan(ticket("a", description="  ")), "description is empty")
        self.refused(plan(ticket("a", ["ghost"])), "neither a ref")
        self.refused(plan(ticket("a", ["b"]), ticket("b", ["a"])), "cycle")
        self.refused(plan(ticket("a", ["DEMO-1"])), "is an epic")

    def test_refuses_when_the_configured_parent_is_not_an_epic(self):
        cfg = copy.deepcopy(PROJECT)
        cfg["modules"]["Demo-App"]["epic"] = "DEMO-5"
        with self.assertRaises(Refused):
            self.jira.create_tickets(cfg, plan(ticket("a")))
        self.assertEqual(self.fake.writes, [])

    def test_refuses_without_exactly_one_active_sprint(self):
        self.fake.sprints = []
        self.refused(plan(ticket("a")), "expected one active sprint")
        self.fake.sprints = [{"id": 7, "name": "S7", "state": "active"}, {"id": 8, "name": "S8", "state": "active"}]
        self.refused(plan(ticket("a")), "expected one active sprint")


class Move(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client(), out=lambda _: None)

    def refused(self, key, stage, text):
        with self.assertRaises(Refused) as ctx:
            self.jira.move(PROJECT, key, stage)
        self.assertIn(text, str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_moves_my_ticket_to_doing_then_review(self):
        self.assertEqual(self.jira.move(PROJECT, "DEMO-5", "doing"), "In Progress")
        self.assertEqual(self.jira.move(PROJECT, "DEMO-5", "review"), "Validation")
        self.assertEqual([b["transition"]["id"] for _, _, b in self.fake.writes], ["21", "41"])

    def test_already_there_writes_nothing(self):
        self.fake.issues["DEMO-5"]["fields"]["status"]["name"] = "In Progress"
        self.assertEqual(self.jira.move(PROJECT, "DEMO-5", "doing"), "In Progress")
        self.assertEqual(self.fake.writes, [])

    def test_dry_run_writes_nothing(self):
        jira = Jira(self.fake.client(), dry_run=True, out=lambda _: None)
        self.assertEqual(jira.move(PROJECT, "DEMO-5", "doing"), "In Progress")
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.fake.issues["DEMO-5"]["fields"]["status"]["name"], "To Do")

    def test_refuses_done_todo_and_unknown_stages(self):
        for stage in ("done", "todo", "blocked", "Done"):
            self.refused("DEMO-5", stage, "only doing and review")

    def test_refuses_someone_elses_ticket_and_epics(self):
        self.refused("DEMO-6", "doing", "not assigned to you")
        self.refused("DEMO-1", "doing", "epics are never moved")

    def test_nothing_moves_to_done_even_when_a_hand_edited_project_file_maps_a_stage_to_it(self):
        for stage in ("doing", "review"):
            cfg = copy.deepcopy(PROJECT)
            cfg["stages"][stage] = "Done"
            self.refused_cfg(cfg, "DEMO-5", stage, "done category")
        self.assertEqual(self.fake.issues["DEMO-5"]["fields"]["status"]["name"], "To Do")

    def test_a_transition_whose_target_category_is_unknown_is_refused(self):
        original = self.fake._ok
        def without_category(payload):
            if isinstance(payload, dict) and "transitions" in payload:
                for t in payload["transitions"]:
                    t["to"].pop("statusCategory")
            return original(payload)
        self.fake._ok = without_category
        self.refused("DEMO-5", "doing", "category")

    def refused_cfg(self, cfg, key, stage, text):
        with self.assertRaises(Refused) as ctx:
            self.jira.move(cfg, key, stage)
        self.assertIn(text, str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_refuses_a_ticket_from_another_project(self):
        self.fake.issues["DEMO-5"]["fields"]["project"]["key"] = "OTHER"
        self.refused("DEMO-5", "doing", "is not in DEMO")


class WritePath(unittest.TestCase):
    def test_only_three_endpoints_can_be_written(self):
        fake = FakeJira()
        jira = Jira(fake.client())
        for path in ("/rest/api/3/issue/DEMO-5", "/rest/api/3/issue/DEMO-5/comment", "/rest/api/3/project",
                     "/rest/api/3/issue/DEMO-5/transitions/../../DEMO-1"):
            with self.assertRaises(Refused):
                jira._write(path, {})
        self.assertEqual(fake.calls, [])

    def test_no_request_is_ever_a_put_or_delete(self):
        fake = FakeJira()
        jira = Jira(fake.client(), out=lambda _: None)
        jira.create_tickets(PROJECT, plan(ticket("ui", ["api"]), ticket("api")))
        jira.move(PROJECT, "DEMO-5", "review")
        self.assertEqual({m for m, _, _ in fake.calls}, {"GET", "POST"})


if __name__ == "__main__":
    unittest.main()
