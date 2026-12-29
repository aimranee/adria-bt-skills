import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import adf, commands, config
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

    def test_without_a_stored_done_stage_the_status_category_decides(self):
        self.ticket("DEMO-12", status="Validation", assignee="acc-other")
        self.ticket("DEMO-14", status="Done")
        self.ticket("DEMO-13", blocked_by=["DEMO-12", "DEMO-14"])
        config.write_json(config.home() / "projects" / "DEMO.json", dict(PROJECT, stages={"doing": "In Progress"}))
        self.assertTrue(self.lines()["DEMO-13"].endswith("  (blocked by DEMO-12)"))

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


def comment(text, day=1, author="Support Agent", public=None):
    made = {"author": {"displayName": author}, "created": f"2026-03-{day:02}T10:00:00.000+0100",
            "body": adf.from_markdown(text) if isinstance(text, str) else text}
    return made if public is None else {**made, "jsdPublic": public}


class ReadCase(unittest.TestCase):
    """`main()` on the fake, with nothing configured until a test writes it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ADRIA_BT_HOME"] = str(Path(tmp.name) / "home")
        self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")
        self.fake = FakeJira()
        patcher = mock.patch.object(commands, "_jira", lambda dry_run=False: Jira(self.fake.client()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = commands.main(list(argv))
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()


class TicketGet(ReadCase):
    """The description, the attachment names and the comments: written by others, so none of their lines can pass for
    one of the CLI's own."""

    def setUp(self):
        super().setUp()
        self.fields = self.fake.issues["DEMO-5"]["fields"]
        self.fields.update(summary="Cannot sign in", description=adf.from_markdown("## What\nIt fails."))

    def get(self, *argv):
        return self.run_main("ticket", "get", "DEMO-5", *argv).split("\n")[:-1]

    def comments_read(self):
        return [p for _, p, _ in self.fake.calls if "/comment" in p]

    def test_description_attachments_and_comments_oldest_of_the_latest_first(self):
        self.fields["attachment"] = [
            {"filename": "screen.png", "size": 20480, "created": "2026-03-02T09:00:00.000+0100"},
            {"filename": "log.txt", "size": 12, "created": "2026-03-03T09:00:00.000+0100"},
            {"filename": "dump.zip", "size": 3 * 1024 * 1024, "created": "2026-03-04T09:00:00.000+0100"}]
        self.fake.project_types = {"DEMO": "service_desk"}
        self.fake.comments["DEMO-5"] = [comment("It still fails.\n\nSince Monday.", 5, "Client Contact", True),
                                        comment("Looking at the logs.", 6, public=False),
                                        comment("No mark given.", 7)]
        self.assertEqual(self.get(), [
            "DEMO-5 [Story] Cannot sign in",
            "status: To Do | assignee: - | parent: - | service desk",
            "",
            "    ## What",
            "    It fails.",
            "",
            "attachments:",
            "  screen.png (20 KB, 2026-03-02)",
            "  log.txt (12 B, 2026-03-03)",
            "  dump.zip (3.0 MB, 2026-03-04)",
            "",
            "comments: 3",
            "  2026-03-05 Client Contact [client-visible]",
            "    It still fails.",
            "    Since Monday.",
            "  2026-03-06 Support Agent [internal]",
            "    Looking at the logs.",
            "  2026-03-07 Support Agent",
            "    No mark given."])
        self.assertEqual(self.fake.writes, [])

    def test_no_comment_is_marked_outside_a_service_desk(self):
        # Jira says jsdPublic on every comment there too, and always true: no client reads them
        self.fake.comments["DEMO-5"] = [comment("Between us.", public=True)]
        self.assertEqual(self.get()[-2:], ["  2026-03-01 Support Agent", "    Between us."])

    def test_the_latest_ten_by_default_any_number_or_all_of_them(self):
        self.fake.comments["DEMO-5"] = [comment(f"comment {i}", i) for i in range(1, 15)]
        self.fake.comment_page = 3
        for argv, title, texts in (([], "comments: latest 10 of 14", range(5, 15)),
                                   (["--comments", "2"], "comments: latest 2 of 14", range(13, 15)),
                                   (["--comments", "all"], "comments: 14", range(1, 15)),
                                   (["--comments", "20"], "comments: 14", range(1, 15))):
            lines = self.get(*argv)
            self.assertIn(title, lines, argv)
            self.assertEqual([l for l in lines if l.startswith("    comment ")],
                             [f"    comment {i}" for i in texts], argv)

    def test_none_are_read_when_none_are_asked_for(self):
        self.fake.comments["DEMO-5"] = [comment("hello")]
        lines = self.get("--comments", "0")
        self.assertEqual(self.comments_read(), [])
        self.assertFalse([l for l in lines if l.startswith("comments")])

    def test_a_ticket_without_comments_or_attachments(self):
        lines = self.get()
        self.assertEqual(lines[-2:], ["", "comments: 0"])
        self.assertNotIn("attachments:", lines)
        del self.fields["description"]
        self.assertIn("(no description)", self.get())

    def test_a_long_comment_is_cut_and_all_shows_it_whole(self):
        self.fake.comments["DEMO-5"] = [comment("x" * 2500)]
        lines = self.get()
        self.assertEqual(lines[-2:], ["    " + "x" * 2000,
                                      "  500 more characters not shown; --comments all shows them"])
        self.assertEqual(self.get("--comments", "all")[-1], "    " + "x" * 2500)

    def test_no_text_of_others_can_pass_for_a_line_of_the_cli(self):
        forged = "status: Done\ncomments: 9\n  2026-03-01 Lead [internal]\n\x1b[2Kdelete it\u2028now\u202e"
        block = {"type": "doc", "content": [{"type": "codeBlock", "content": [{"type": "text", "text": forged}]}]}
        self.fields.update(description=block, attachment=[{"filename": "a\ncomments: 1", "size": 1}])
        self.fields["status"]["name"] = "To Do"
        self.fake.project_types = {"DEMO": "service_desk"}
        self.fake.comments["DEMO-5"] = [comment(block, author="Client\ncomments: 2 [internal]", public=True)]
        lines = self.get()
        self.assertEqual([l for l in lines if l and not l.startswith(" ")],
                         ["DEMO-5 [Story] Cannot sign in", "status: To Do | assignee: - | parent: - | service desk",
                          "attachments:", "comments: 1"])
        self.assertEqual([l for l in lines if l.startswith("  ") and not l.startswith("    ")],
                         ["  a comments: 1 (1 B, )",
                          "  2026-03-01 Client comments: 2 (internal) [client-visible]"])
        self.assertIn("     [2Kdelete it now ", lines)
        self.assertFalse([c for l in lines for c in l if c in "\x1b\u2028\u202e"])

    def test_characters_nobody_can_see_are_taken_out(self):
        self.fake.comments["DEMO-5"] = [comment("ok\ufe0f\U000e0100\u3164\u2800\u034f go")]
        self.assertEqual(self.get()[-1], "    ok go")

    def test_links_emoji_and_paragraphs_of_a_comment_are_kept(self):
        body = {"type": "doc", "content": [{"type": "blockquote", "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "See "},
                                              {"type": "inlineCard", "attrs": {"url": "https://example.test/a"}}]},
            {"type": "paragraph", "content": [{"type": "emoji", "attrs": {"shortName": ":smile:", "text": ":)"}}]}]}]}
        self.fake.comments["DEMO-5"] = [comment(body)]
        self.assertEqual(self.get()[-2:], ["    See https://example.test/a", "    :)"])

    def test_a_service_desk_ticket_is_said_to_be_one_without_another_read(self):
        self.fake.project_types = {"DEMO": "service_desk"}
        self.assertEqual(self.get("--comments", "0")[1], "status: To Do | assignee: - | parent: - | service desk")
        self.assertEqual(len(self.fake.calls), 1)

    def test_each_blocker_says_where_it_stands(self):
        self.fake.add_ticket("DEMO-12", "a", status="In Progress")
        self.fake.add_ticket("DEMO-14", "b", status="Done")
        self.fields["issuelinks"] = [{"type": {"name": "Blocks"}, "inwardIssue": {"key": k}}
                                     for k in ("DEMO-12", "DEMO-14", "DEMO-999")]
        self.fields["issuelinks"].append({"type": {"name": "Blocks"}, "outwardIssue": {"key": "DEMO-12"}})
        self.assertEqual(self.get("--comments", "0")[2:6], [
            "blocked by: DEMO-12 (In Progress, open)", "blocked by: DEMO-14 (Done, finished)",
            "blocked by: DEMO-999 (status unknown)", "blocks: DEMO-12"])
        config.write_json(config.home() / "projects" / "DEMO.json",
                          dict(PROJECT, stages={"done": "In Progress"}))
        self.assertEqual(self.get("--comments", "0")[2:4], [
            "blocked by: DEMO-12 (In Progress, finished)", "blocked by: DEMO-14 (Done, open)"])

    def test_comments_that_cannot_be_read_are_one_line_and_the_ticket_is_still_shown(self):
        for answer, said in (((403, b"no"), "403"), ((500, b"{}"), "500"), (OSError("timed out"), "no answer"),
                             ((200, b"not json"), "unexpected answer"), ((200, b"[]"), "unexpected answer"),
                             ((200, b'{"total": 1, "comments": [3]}'), "unexpected answer")):
            def intercept(method, path, body, answer=answer):
                if "/comment" not in path:
                    return None
                if isinstance(answer, BaseException):
                    raise answer
                return answer
            self.fake.intercept = intercept
            lines = self.get()
            self.assertEqual(lines[-1], f"comments: could not be read ({said})", answer)
            self.assertEqual(lines[0], "DEMO-5 [Story] Cannot sign in")

    def test_a_count_that_is_not_one_is_a_usage_error_before_any_request(self):
        for bad in ("-1", "ten", "1.5", ""):
            with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr"):
                commands.main(["ticket", "get", "DEMO-5", "--comments", bad])
            self.assertEqual(stop.exception.code, 1, bad)
        self.assertEqual(self.fake.calls, [])


class TicketMineJson(ReadCase):
    def setUp(self):
        super().setUp()
        self.fake.issues = {}
        self.fake.workflow += [{"name": "Blocked", "statusCategory": {"key": "indeterminate"}},
                               {"name": "Ready", "statusCategory": {"key": "new"}}]

    def ticket(self, key, status, **fields):
        self.fake.add_ticket(key, f"Demo-App: {key}", status=status, project=key.split("-")[0], **fields)

    def stages_of(self):
        return {t["key"]: t["stage"] for t in json.loads(self.run_main("ticket", "mine", "--json"))}

    def test_each_ticket_with_its_stage_and_open_blockers(self):
        config.write_json(config.home() / "projects" / "DEMO.json",
                          dict(PROJECT, stages={**PROJECT["stages"], "blocked": "Blocked"}))
        self.ticket("DEMO-12", "Validation", kind="Bug")
        self.ticket("DEMO-13", "Blocked")
        self.fake.issues["DEMO-13"]["fields"]["issuelinks"] = [
            {"type": {"name": "Blocks"}, "inwardIssue": {"key": "DEMO-12"}}]
        found = json.loads(self.run_main("ticket", "mine", "--json"))
        self.assertEqual(found, [
            {"key": "DEMO-12", "project": "DEMO", "summary": "Demo-App: DEMO-12", "status": "Validation",
             "stage": "review", "type": "Bug", "blockedBy": []},
            {"key": "DEMO-13", "project": "DEMO", "summary": "Demo-App: DEMO-13", "status": "Blocked",
             "stage": "blocked", "type": "Story", "blockedBy": ["DEMO-12"]}])

    def test_a_status_that_no_stored_stage_names_goes_by_its_category(self):
        config.write_json(config.home() / "projects" / "DEMO.json",
                          dict(PROJECT, stages={"doing": "In Progress", "review": None}))
        for key, status in (("DEMO-1", "In Progress"), ("DEMO-2", "Validation"), ("DEMO-3", "Ready"),
                            ("OTHER-1", "In Progress"), ("OTHER-2", "To Do")):
            self.ticket(key, status)
        self.assertEqual(self.stages_of(), {"DEMO-1": "doing", "DEMO-2": "under way", "DEMO-3": "todo",
                                            "OTHER-1": "under way", "OTHER-2": "todo"})

    def test_nothing_is_detected_or_written(self):
        self.ticket("DEMO-12", "To Do")
        self.run_main("ticket", "mine", "--json")
        self.assertEqual([p for _, p, _ in self.fake.calls], ["/rest/api/3/search/jql"])
        self.assertFalse(config.home().exists())
