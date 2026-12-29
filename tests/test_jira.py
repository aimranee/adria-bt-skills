import copy
import unittest

from unittest import mock

from adria_bt import adf
from adria_bt.http import ApiError, UnusableAnswer
from adria_bt.jira import Jira, Partial, Refused

from .fake_jira import ME, PROJECT, FakeJira


def nth(path_part, n, answer, method="POST"):
    """An intercept for FakeJira: the n-th (0-based) request of this method to a path containing path_part gets
    `answer`: a (status, bytes), or an exception instance to raise."""
    seen = []

    def intercept(m, path, body):
        if m != method or path_part not in path:
            return None
        seen.append(1)
        if len(seen) - 1 != n:
            return None
        if isinstance(answer, BaseException):
            raise answer
        return answer
    return intercept


def plan(*tickets, **extra):
    return {"project": "DEMO", "epic": "DEMO-1", "titlePrefix": "Demo-App", "tickets": list(tickets), **extra}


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
        self.refused(plan(), "no tickets")
        self.refused(plan(ticket("a"), ticket("a")), "unique ref")
        self.refused(plan(ticket("a", summary="Demo-App: Do a")), "must not repeat the prefix")
        self.refused(plan(ticket("a", summary="x" * 250)), "longer than")
        self.refused(plan(ticket("a", description="  ")), "description is empty")
        self.refused(plan(ticket("a", ["ghost"])), "neither a ref")
        self.refused(plan(ticket("a", ["b"]), ticket("b", ["a"])), "cycle")
        self.refused(plan(ticket("a", ["DEMO-1"])), "is an epic")

    def test_refuses_without_exactly_one_active_sprint(self):
        self.fake.sprints = []
        self.refused(plan(ticket("a")), "expected one active sprint")
        self.fake.sprints = [{"id": 7, "name": "S7", "state": "active"}, {"id": 8, "name": "S8", "state": "active"}]
        self.refused(plan(ticket("a")), "expected one active sprint")


class ProjectEpicAndPrefix(unittest.TestCase):
    """The plan says where the tickets go, so these refusals are the guardrail: nothing of a refused plan is sent."""

    def setUp(self):
        self.fake = FakeJira()
        self.lines = []
        self.jira = Jira(self.fake.client(), out=self.lines.append)

    def refused(self, the_plan, *reasons, cfg=PROJECT):
        with self.assertRaises(Refused) as ctx:
            self.jira.create_tickets(cfg, the_plan)
        self.assertEqual(ctx.exception.reasons, list(reasons), the_plan)
        self.assertEqual(self.fake.writes, [], "a refused plan must write nothing")

    def add_epic(self, key, **fields):
        self.fake.add_ticket(key, f"{key} epic", kind="Epic", level=1, project=key.split("-")[0], **fields)

    def test_the_tickets_go_under_the_plans_epic_with_its_prefix(self):
        self.add_epic("DEMO-2")
        self.jira.create_tickets(PROJECT, plan(ticket("a"), epic="DEMO-2", titlePrefix=" Shop "))
        [(_, _, body)] = self.fake.writes
        self.assertEqual((body["fields"]["parent"], body["fields"]["summary"]), ({"key": "DEMO-2"}, "Shop: Do a"))

    def test_a_title_of_two_lines_or_with_hidden_text_is_refused(self):
        for summary in ("Do a\nepic: DEMO-2 Another", "Do a\u202eb", "Do\x1b[2Ja", "Do\u2028a"):
            self.refused(plan(ticket("a", summary=summary)), "ticket a: summary must be one line of visible text")

    def test_an_epic_named_by_its_former_key_is_shown_and_used_under_its_key_now(self):
        read = self.jira.issue
        self.jira.issue = lambda key, *fields: read("DEMO-1" if key == "OLD-1" else key, *fields)
        self.jira.create_tickets(PROJECT, plan(ticket("a"), epic="OLD-1"))
        self.assertEqual(self.lines[0], "epic: DEMO-1 Demo-App epic")
        self.assertEqual(self.fake.writes[0][2]["fields"]["parent"], {"key": "DEMO-1"})

    def test_the_epic_is_named_before_the_sprint_and_before_any_write(self):
        seen = []
        jira = Jira(self.fake.client(), out=lambda line: seen.append((line, len(self.fake.writes))))
        self.fake.issues["DEMO-1"]["fields"]["summary"] = "Demo\u2028App epic"
        jira.create_tickets(PROJECT, plan(ticket("a")))
        self.assertEqual(seen[:2], [("epic: DEMO-1 Demo App epic", 0), ("sprint: Sprint 7 (7)", 0)])

    def test_a_module_is_refused_and_the_three_fields_are_named(self):
        self.refused({"module": "Demo-App", "tickets": [ticket("a")]},
                     'the plan has "module", which no longer exists: name "project" (KEY), "epic" (KEY-1) and '
                     '"titlePrefix" in its place')
        self.assertEqual(self.fake.calls, [])

    def test_a_project_the_token_cannot_see(self):
        cfg = dict(copy.deepcopy(PROJECT), key="NOPE")
        self.refused(plan(ticket("a"), project="NOPE", epic="NOPE-1"),
                     "project NOPE: no such project, or you cannot see it", cfg=cfg)

    def test_the_configuration_of_another_project(self):
        self.refused(plan(ticket("a"), project="OTHER"), "the plan is for OTHER, not DEMO")

    def test_an_epic_that_does_not_exist(self):
        self.refused(plan(ticket("a"), epic="DEMO-404"), "DEMO-404: no such ticket, or you cannot see it")

    def test_an_epic_that_is_not_at_the_epic_level(self):
        self.refused(plan(ticket("a"), epic="DEMO-5"), "DEMO-5 is not an epic")

    def test_an_epic_of_another_project(self):
        self.add_epic("OTHER-1")
        self.refused(plan(ticket("a"), epic="OTHER-1"), "OTHER-1 is in OTHER, not DEMO")

    def test_an_epic_in_the_done_category(self):
        self.add_epic("DEMO-2", status="Done")
        self.refused(plan(ticket("a"), epic="DEMO-2"), "DEMO-2 is in the done category")

    def test_an_epic_whose_category_cannot_be_told(self):
        self.add_epic("DEMO-2", status="Somewhere")
        self.refused(plan(ticket("a"), epic="DEMO-2"),
                     "DEMO-2: cannot tell whether it is finished; nothing is created under it")

    def test_a_title_prefix_that_cannot_start_a_title(self):
        for bad, reason in (("", '"titlePrefix" is empty'), ("   ", '"titlePrefix" is empty'),
                            ("Shop\n", '"titlePrefix" must be one line of visible text'),
                            ("Sh\u2028op", '"titlePrefix" must be one line of visible text'),
                            ("Sh\u202eop", '"titlePrefix" must be one line of visible text'),
                            ("S" * 41, '"titlePrefix" is longer than 40 characters'),
                            ("Shop: Admin", '"titlePrefix" must not hold a colon; it is added for you'),
                            (None, '"titlePrefix" must be a string'), (["Shop"], '"titlePrefix" must be a string')):
            self.refused(plan(ticket("a"), titlePrefix=bad), reason)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(len(self.jira.create_tickets(PROJECT, plan(ticket("a"), titlePrefix="S" * 40))), 1)

    def test_a_project_or_epic_that_is_not_a_key_reaches_no_request(self):
        for bad in (None, "demo", "../x", "DEMO\n", "DEMO OR 1=1", 3):
            self.refused(plan(ticket("a"), project=bad), '"project" must be a Jira project key like ABC')
        for bad in (None, "DEMO", "DEMO-1/transitions", "DEMO-1\n", "../DEMO-1", 3):
            self.refused(plan(ticket("a"), epic=bad), '"epic" must be a ticket key like ABC-1')
        self.assertEqual(self.fake.calls, [])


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

    def test_with_partial_stages_a_decided_one_is_moved_to(self):
        cfg = dict(copy.deepcopy(PROJECT), stages={"review": "Validation"})
        self.assertEqual(self.jira.move(cfg, "DEMO-5", "review"), "Validation")

    def test_nothing_moves_to_done_when_no_done_stage_is_stored(self):
        for stages in ({"doing": "Done"}, {}):
            cfg = dict(copy.deepcopy(PROJECT), stages=stages)
            self.fake.transitions = {"31": "Done"}
            with self.assertRaises(Refused):
                self.jira.move(cfg, "DEMO-5", "doing")
        self.assertEqual(self.fake.writes, [])

    def test_already_there_writes_nothing(self):
        self.fake.issues["DEMO-5"]["fields"]["status"]["name"] = "In Progress"
        self.assertIsNone(self.jira.move(PROJECT, "DEMO-5", "doing"), "no move was made")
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

    def test_only_a_standard_ticket_or_a_sub_task_is_moved(self):
        kind = self.fake.issues["DEMO-5"]["fields"]["issuetype"]
        for level in (2, None, "0"):
            kind["hierarchyLevel"] = level
            self.refused("DEMO-5", "doing", "only standard tickets and sub-tasks are moved")
        del kind["hierarchyLevel"]
        self.refused("DEMO-5", "doing", "only standard tickets and sub-tasks are moved")
        kind["hierarchyLevel"] = -1
        self.assertEqual(self.jira.move(PROJECT, "DEMO-5", "doing"), "In Progress")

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

    def partial(self):
        with self.assertRaises(Partial) as ctx:
            self.jira.move(PROJECT, "DEMO-5", "doing")
        return ctx.exception

    def test_a_status_that_differs_on_read_back_is_partial_and_lists_the_transition(self):
        self.fake.keep_transitions = True
        e = self.partial()
        self.assertEqual(e.written, ["transition to In Progress sent for DEMO-5"])
        self.assertIn("'To Do' after the move", e.failure)

    def test_a_read_back_that_fails_is_partial(self):
        for answer in ((500, b"{}"), (404, b"{}"), (200, b"{}"), (200, b"[]"), (200, b"not json")):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda _: None)
            seen = []

            def after_the_write(method, path, body, answer=answer, seen=seen):
                if method == "POST" and path.endswith("/transitions"):
                    seen.append(1)
                if seen and method == "GET" and "fields=status" in path:
                    return answer
            self.fake.intercept = after_the_write
            e = self.partial()
            self.assertEqual(e.written, ["transition to In Progress sent for DEMO-5"], answer)

    def test_a_transition_with_no_answer_or_an_unusable_one_is_unknown(self):
        for answer in (OSError("timed out"), (204, b"garbage"), (200, b"["), (500, b"{}"), (502, b"bad gateway"),
                       (504, b""), (302, b""), (307, b"")):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda _: None)
            self.fake.intercept = nth("/transitions", 0, answer)
            e = self.partial()
            self.assertEqual(e.written, ["sent, outcome unknown: transition to In Progress for DEMO-5"], answer)

    def test_a_transition_answered_with_a_4xx_was_not_written_and_is_a_plain_error(self):
        for status in (400, 403, 404, 409):
            self.fake.intercept = nth("/transitions", 0, (status, b'{"errorMessages": ["no"]}'))
            with self.assertRaises(ApiError) as ctx:
                self.jira.move(PROJECT, "DEMO-5", "doing")
            self.assertEqual(ctx.exception.status, status)

    def test_an_interruption_after_the_transition_is_partial(self):
        seen = []

        def interrupt(method, path, body):
            if method == "POST" and path.endswith("/transitions"):
                seen.append(1)
            if seen and method == "GET":
                raise KeyboardInterrupt()
        self.fake.intercept = interrupt
        self.assertIn("interrupted", self.partial().failure)

    def test_a_dry_run_that_fails_is_not_partial(self):
        jira = Jira(self.fake.client(), dry_run=True, out=lambda _: None)
        self.fake.intercept = nth("/transitions", 0, (500, b"{}"), method="GET")
        with self.assertRaises(ApiError):
            jira.move(PROJECT, "DEMO-5", "doing")


class WritePath(unittest.TestCase):
    def test_only_three_endpoints_can_be_written(self):
        fake = FakeJira()
        jira = Jira(fake.client())
        for path in ("/rest/api/3/issue/DEMO-5", "/rest/api/3/issue/DEMO-5/comment", "/rest/api/3/project",
                     "/rest/api/3/issue/DEMO-5/transitions/../../DEMO-1", "/rest/api/3/issue\n",
                     "/rest/api/3/issueLink\n", "/rest/api/3/issue/DEMO-5/transitions\n"):
            with self.assertRaises(Refused):
                jira._write(path, {})
        self.assertEqual(fake.calls, [])

    def test_no_request_is_ever_a_put_or_delete(self):
        fake = FakeJira()
        jira = Jira(fake.client(), out=lambda _: None)
        jira.create_tickets(PROJECT, plan(ticket("ui", ["api"]), ticket("api")))
        jira.move(PROJECT, "DEMO-5", "review")
        self.assertEqual({m for m, _, _ in fake.calls}, {"GET", "POST"})


class PartialCreate(unittest.TestCase):
    """Once something is written, a later failure is a partial outcome that lists what exists."""

    def setUp(self):
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client(), out=lambda line: None)
        self.plan = plan(ticket("ui", ["api"]), ticket("api"), ticket("docs"))

    def partial(self, cfg=PROJECT):
        with self.assertRaises(Partial) as ctx:
            self.jira.create_tickets(cfg, self.plan)
        return ctx.exception

    TICKETS = ["DEMO-100: Demo-App: Do api", "DEMO-101: Demo-App: Do docs", "DEMO-102: Demo-App: Do ui"]

    def test_a_later_ticket_refused_with_a_4xx_was_not_written_and_only_the_earlier_ones_are_listed(self):
        self.fake.creates_allowed = 2
        e = self.partial()
        self.assertEqual(e.written, self.TICKETS[:2])
        self.assertIn("HTTP 400", e.failure)
        self.assertEqual(sorted(k for k in self.fake.issues if int(k.split("-")[1]) >= 100), ["DEMO-100", "DEMO-101"])

    def test_a_later_ticket_answered_with_a_5xx_is_unknown(self):
        for status in (500, 502, 504):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda line: None)
            self.fake.creates_allowed, self.fake.fail_status = 2, status
            e = self.partial()
            self.assertEqual(e.written, self.TICKETS[:2] + ["sent, outcome unknown: Demo-App: Do ui"], status)
            self.assertIn(f"HTTP {status}", e.failure)

    def test_a_link_refused_with_a_4xx_lists_the_tickets_and_no_unknown_line(self):
        self.fake.links_fail = True
        e = self.partial()
        self.assertEqual(e.written, self.TICKETS)
        self.assertIn("HTTP 400", e.failure)

    def test_a_link_answered_with_a_5xx_is_unknown(self):
        self.fake.links_fail, self.fake.fail_status = True, 502
        e = self.partial()
        self.assertEqual(e.written, self.TICKETS + ["sent, outcome unknown: link: DEMO-100 blocks DEMO-102"])
        self.assertIn("HTTP 502", e.failure)

    def test_a_later_link_failing_also_lists_the_links_that_were_made(self):
        for status in (404, 503):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda line: None)
            plan_ = plan(ticket("a"), ticket("b", ["a"]), ticket("c", ["a", "b"]))
            real = self.fake._transport
            links = []

            def flaky(method, url, headers, data, status=status, links=links, real=real):
                if url.endswith("/issueLink"):
                    links.append(1)
                    if len(links) == 2:
                        return status, b"{}"
                return real(method, url, headers, data)
            self.jira.client._transport = flaky
            with self.assertRaises(Partial) as ctx:
                self.jira.create_tickets(PROJECT, plan_)
            written = ctx.exception.written
            self.assertEqual(written[:4], ["DEMO-100: Demo-App: Do a", "DEMO-101: Demo-App: Do b",
                                           "DEMO-102: Demo-App: Do c", "link: DEMO-100 blocks DEMO-101"])
            self.assertEqual(written[4:], [] if status == 404 else ["sent, outcome unknown: link: DEMO-100 blocks DEMO-102"],
                             status)

    def test_a_link_missing_afterwards_lists_what_was_written(self):
        self.fake.links_dropped = True
        e = self.partial()
        self.assertEqual(len(e.written), 3 + 1, "three tickets and the one link that was sent")
        self.assertIn("not shown as blocked by", e.failure)

    def test_a_4xx_on_the_first_write_is_a_plain_error(self):
        self.fake.creates_allowed = 0
        with self.assertRaises(ApiError) as ctx:
            self.jira.create_tickets(PROJECT, self.plan)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual([k for k in self.fake.issues if int(k.split("-")[1]) >= 100], [], "nothing was created")

    def test_a_5xx_on_the_first_write_is_unknown_even_though_nothing_came_back(self):
        for status in (500, 502, 504):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda line: None)
            self.fake.creates_allowed, self.fake.fail_status = 0, status
            self.unknown(None, ["sent, outcome unknown: Demo-App: Do api"], f"HTTP {status}")

    def test_a_dry_run_never_reports_a_partial_outcome(self):
        """The first ticket 'would be created', then the second fails: still a plain error, nothing was sent."""
        jira = Jira(self.fake.client(), dry_run=True, out=lambda line: None)
        real, calls = adf.from_markdown, []

        def fails_second(text):
            calls.append(1)
            if len(calls) == 2:
                raise ValueError("cannot convert")
            return real(text)
        with mock.patch.object(adf, "from_markdown", fails_second), self.assertRaises(ValueError):
            jira.create_tickets(PROJECT, self.plan)
        self.assertEqual(self.fake.writes, [])

    # ---- a write that was sent but whose outcome is not known ----

    def unknown(self, intercept, expected_written, failure=None, plan_=None):
        if intercept is not None:
            self.fake.intercept = intercept
        with self.assertRaises(Partial) as ctx:
            self.jira.create_tickets(PROJECT, plan_ or self.plan)
        self.assertEqual(ctx.exception.written, expected_written)
        if failure:
            self.assertIn(failure, ctx.exception.failure)
        return ctx.exception

    def test_a_second_create_with_a_body_that_is_not_json_is_unknown_and_the_first_is_listed(self):
        self.unknown(nth("/rest/api/3/issue", 1, (200, b"<html>gateway</html>")),
                     ["DEMO-100: Demo-App: Do api", "sent, outcome unknown: Demo-App: Do docs"], "not JSON")

    def test_a_second_create_answering_a_list_is_unknown(self):
        self.unknown(nth("/rest/api/3/issue", 1, (200, b"[]")),
                     ["DEMO-100: Demo-App: Do api", "sent, outcome unknown: Demo-App: Do docs"], "holds no ticket key")

    def test_a_create_answering_without_a_usable_key_is_unknown(self):
        for body in (b"{}", b'{"key": 5}', b'{"key": "not a key"}', b'{"key": "DEMO-1\\n"}', b"null", b"3"):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda line: None)
            self.unknown(nth("/rest/api/3/issue", 0, (200, body)), ["sent, outcome unknown: Demo-App: Do api"],
                         "holds no ticket key")

    def test_a_first_create_that_times_out_is_unknown_not_a_plain_error(self):
        e = self.unknown(nth("/rest/api/3/issue", 0, OSError("timed out")), ["sent, outcome unknown: Demo-App: Do api"])
        self.assertIn("no answer", e.failure)

    def test_a_first_create_with_an_unusable_2xx_body_is_unknown(self):
        self.unknown(nth("/rest/api/3/issue", 0, (201, b"oops")), ["sent, outcome unknown: Demo-App: Do api"])

    def test_a_link_answering_with_a_body_that_is_not_json_is_unknown(self):
        e = self.unknown(nth("/rest/api/3/issueLink", 0, (201, b"created")),
                         ["DEMO-100: Demo-App: Do api", "DEMO-101: Demo-App: Do docs", "DEMO-102: Demo-App: Do ui",
                          "sent, outcome unknown: link: DEMO-100 blocks DEMO-102"])
        self.assertIn("not JSON", e.failure)

    def test_a_link_that_times_out_is_unknown(self):
        self.unknown(nth("/rest/api/3/issueLink", 0, OSError("timed out")),
                     ["DEMO-100: Demo-App: Do api", "DEMO-101: Demo-App: Do docs", "DEMO-102: Demo-App: Do ui",
                      "sent, outcome unknown: link: DEMO-100 blocks DEMO-102"])

    # ---- a write Jira answered with an error was not written ----

    def test_an_answered_error_on_the_first_create_is_a_plain_error(self):
        self.fake.intercept = nth("/rest/api/3/issue", 0, (403, b'{"errorMessages": ["no"]}'))
        with self.assertRaises(ApiError) as ctx:
            self.jira.create_tickets(PROJECT, self.plan)
        self.assertEqual(ctx.exception.status, 403)

    def test_an_answered_error_on_a_later_create_lists_only_what_exists(self):
        self.fake.intercept = nth("/rest/api/3/issue", 1, (400, b'{"errors": {}}'))
        with self.assertRaises(Partial) as ctx:
            self.jira.create_tickets(PROJECT, self.plan)
        self.assertEqual(ctx.exception.written, ["DEMO-100: Demo-App: Do api"])

    # ---- failures after a write, whatever they are ----

    def test_a_link_check_that_reads_back_nothing_useful_is_partial(self):
        for payload in (b"{}", b'{"fields": {"issuelinks": [{"type": 5}]}}', b'{"fields": {"issuelinks": [{}]}}',
                        b'{"fields": null}', b"[]"):
            self.fake = FakeJira()
            self.jira = Jira(self.fake.client(), out=lambda line: None)
            e = self.unknown(nth("fields=issuelinks", 0, (200, payload), method="GET"),
                             ["DEMO-100: Demo-App: Do api", "DEMO-101: Demo-App: Do docs", "DEMO-102: Demo-App: Do ui",
                              "link: DEMO-100 blocks DEMO-102"])
            self.assertTrue(e.failure, payload)

    def test_an_interruption_after_a_write_is_partial_and_before_any_write_is_not(self):
        self.fake.intercept = nth("fields=issuelinks", 0, KeyboardInterrupt(), method="GET")
        with self.assertRaises(Partial) as ctx:
            self.jira.create_tickets(PROJECT, self.plan)
        self.assertEqual(len(ctx.exception.written), 4)
        self.assertIn("interrupted", ctx.exception.failure)
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client(), out=lambda line: None)
        self.fake.intercept = nth("/rest/api/3/issue/DEMO-1", 0, KeyboardInterrupt(), method="GET")
        with self.assertRaises(KeyboardInterrupt):
            self.jira.create_tickets(PROJECT, self.plan)

    def test_an_interruption_while_a_create_is_in_flight_leaves_it_unknown(self):
        self.unknown(nth("/rest/api/3/issue", 1, KeyboardInterrupt()),
                     ["DEMO-100: Demo-App: Do api", "sent, outcome unknown: Demo-App: Do docs"], "interrupted")


class Transport(unittest.TestCase):
    def client(self, transport):
        from adria_bt.http import Client
        return Client("https://jira.test", "me@test", "invented-api-token", transport=transport)

    def test_a_cut_answer_is_no_answer(self):
        import http.client

        def cut(*a):
            raise http.client.IncompleteRead(b"partial")
        with self.assertRaises(ApiError) as ctx:
            self.client(cut).request("POST", "/x", {})
        self.assertEqual(ctx.exception.status, 0)
        self.assertFalse(ctx.exception.refused_by_server)

    def test_a_2xx_body_that_is_not_json_is_an_unusable_answer_not_a_refusal(self):
        with self.assertRaises(UnusableAnswer) as ctx:
            self.client(lambda *a: (201, b"<html>")).request("POST", "/x", {})
        self.assertEqual(ctx.exception.status, 201)
        self.assertFalse(ctx.exception.refused_by_server)

    def test_only_a_4xx_status_is_a_refusal_by_the_server(self):
        for status, refused in ((400, True), (401, True), (404, True), (499, True), (500, False), (502, False),
                                (504, False)):
            with self.assertRaises(ApiError) as ctx:
                self.client(lambda *a, status=status: (status, b"{}")).request("POST", "/x", {})
            self.assertEqual(ctx.exception.refused_by_server, refused, status)


class MalformedPlans(unittest.TestCase):
    """A plan that is not shaped like a plan is refused with a reason, never a traceback."""

    def setUp(self):
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client(), out=lambda _: None)

    def refused(self, the_plan, text):
        with self.assertRaises(Refused) as ctx:
            self.jira.create_tickets(PROJECT, the_plan)
        self.assertIn(text, str(ctx.exception), the_plan)
        self.assertEqual(self.fake.writes, [])

    def test_the_plan_must_be_an_object(self):
        for bad in ([], "plan", 3, None, [ticket("a")]):
            self.refused(bad, "plan must be a JSON object")

    def test_tickets_must_be_a_list_of_objects(self):
        for bad in ("a", {"ref": "a"}, 3):
            self.refused(plan() | {"tickets": bad}, "tickets must be a list")
        for bad in ("a", 3, None, ["a"]):
            self.refused(plan(bad), "must be an object")

    def test_text_fields_must_be_strings(self):
        for field in ("ref", "type", "summary", "description"):
            for bad in (5, ["x"], {"a": 1}, True):
                t = ticket("a")
                t[field] = bad
                self.refused(plan(t), f"{field} must be a string")

    def test_blocked_by_must_be_a_list_of_strings(self):
        for bad in ("t1", 5, {"a": 1}, [1], ["t1", None]):
            t = ticket("a")
            t["blockedBy"] = bad
            self.refused(plan(ticket("t1"), t), "blockedBy must be a list of strings")

    def test_a_missing_blocked_by_or_a_null_one_is_fine(self):
        t = ticket("a")
        del t["blockedBy"]
        u = ticket("b")
        u["blockedBy"] = None
        self.assertEqual(len(self.jira.create_tickets(PROJECT, plan(t, u))), 2)

    def test_a_blocker_key_must_match_exactly(self):
        for bad in ("DEMO-5\n", "DEMO-5 ", "xDEMO-5x", "demo-5", "DEMO-5;"):
            self.refused(plan(ticket("a", [bad])), "neither a ref")
        self.assertEqual(len(self.jira.create_tickets(PROJECT, plan(ticket("a", ["DEMO-5"])))), 1)

    def test_the_sprint_must_be_an_id_or_none(self):
        for bad in (True, False, "7", 1.5, [7], {"id": 7}):
            self.refused(plan(ticket("a"), sprint=bad), '"sprint" must be')


class PrefixCheck(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.jira = Jira(self.fake.client(), out=lambda _: None)

    def accepted(self, summary):
        self.assertEqual(len(self.jira.create_tickets(PROJECT, plan(ticket("a", summary=summary)))), 1, summary)

    def refused(self, summary):
        with self.assertRaises(Refused) as ctx:
            self.jira.create_tickets(PROJECT, plan(ticket("a", summary=summary)))
        self.assertIn("must not repeat the prefix", str(ctx.exception), summary)

    def test_a_word_that_merely_starts_with_the_prefix_is_fine(self):
        for summary in ("Demo-Apps list page", "Demo-Appointment form", "Demo-App2 screen"):
            self.accepted(summary)

    def test_the_prefix_followed_by_nothing_or_a_separator_is_refused(self):
        for summary in ("Demo-App", "Demo-App: list", "demo-app list page", "Demo-App - list", "DEMO-APP, list",
                        "Demo-App\tlist"):
            self.refused(summary)


class PinnedSprintName(unittest.TestCase):
    """The sprint's name is only for the person approving; no failure in finding it may stop a pinned sprint."""

    def setUp(self):
        self.fake = FakeJira()
        self.lines = []
        self.jira = Jira(self.fake.client(), out=self.lines.append)

    def test_a_failed_name_lookup_does_not_stop_a_pinned_sprint(self):
        self.fake.sprint_search_fails = True
        self.jira.create_tickets(PROJECT, plan(ticket("a"), sprint=9))
        self.assertEqual(self.lines[1], "sprint: 9")
        self.assertEqual(self.fake.writes[0][2]["fields"]["customfield_1"], 9)

    def test_a_malformed_sprint_answer_does_not_stop_a_pinned_sprint(self):
        for sprints in (["garbage"], [{"state": "active"}], [{"id": 7, "state": "active"}], "text", [None, 3]):
            self.fake = FakeJira()
            self.fake.sprints = sprints
            self.lines.clear()
            self.jira = Jira(self.fake.client(), out=self.lines.append)
            self.jira.create_tickets(PROJECT, plan(ticket("a"), sprint=7))
            self.assertEqual(self.lines[1], "sprint: 7", sprints)

    def test_a_sprint_search_answering_something_else_than_an_object_does_not_stop_a_pinned_sprint(self):
        self.fake.intercept = nth("/search/jql", 0, (200, b"[]"))
        self.jira.create_tickets(PROJECT, plan(ticket("a"), sprint=7))
        self.assertEqual(self.lines[1], "sprint: 7")

    def test_a_malformed_sprint_answer_for_the_active_sprint_is_an_error_not_a_guess(self):
        self.fake.sprints = ["garbage"]
        with self.assertRaises(UnusableAnswer):
            self.jira.create_tickets(PROJECT, plan(ticket("a")))
        self.assertEqual(self.fake.writes, [])


class SprintLine(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.lines = []

    def run_plan(self, cfg=PROJECT, dry_run=False, **extra):
        Jira(self.fake.client(), dry_run=dry_run, out=self.lines.append).create_tickets(cfg, plan(ticket("a"), **extra))
        return self.lines

    def test_the_active_sprint_is_named_before_the_first_write(self):
        for dry_run in (True, False):
            self.lines.clear()
            lines = self.run_plan(dry_run=dry_run)
            self.assertEqual(lines[1], "sprint: Sprint 7 (7)")

    def test_the_sprint_line_comes_before_any_request_is_written(self):
        writes_when_printed = []
        jira = Jira(self.fake.client(), out=lambda line: writes_when_printed.append(
            (line, len(self.fake.writes))) if line.startswith("sprint:") else None)
        jira.create_tickets(PROJECT, plan(ticket("a")))
        self.assertEqual(writes_when_printed, [("sprint: Sprint 7 (7)", 0)])

    def test_a_pinned_sprint_shows_the_name_when_it_is_the_active_one(self):
        self.assertEqual(self.run_plan(sprint=7)[1], "sprint: Sprint 7 (7)")

    def test_a_pinned_sprint_that_is_not_active_shows_the_id(self):
        self.assertEqual(self.run_plan(sprint=9)[1], "sprint: 9")

    def test_a_pinned_sprint_works_when_there_is_no_single_active_sprint(self):
        self.fake.sprints = []
        self.assertEqual(self.run_plan(sprint=9)[1], "sprint: 9")

    def test_none_is_said_when_the_plan_opts_out_or_the_project_has_no_sprints(self):
        self.assertEqual(self.run_plan(sprint="none")[1], "sprint: none")
        self.lines.clear()
        cfg = dict(copy.deepcopy(PROJECT), sprintField=None)
        self.assertEqual(self.run_plan(cfg)[1], "sprint: none")

    def test_a_refused_plan_prints_no_sprint_line(self):
        with self.assertRaises(Refused):
            Jira(self.fake.client(), out=self.lines.append).create_tickets(PROJECT, plan())
        self.assertEqual(self.lines, [])


if __name__ == "__main__":
    unittest.main()
