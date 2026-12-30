"""A Jira project's configuration: listed, shown, set up, and detected at first use by every command that needs it."""
import contextlib
import copy
import io
import json
import unittest

from adria_bt import config

from .fake_jira import PROJECT
from .test_commands_setup import CommandCase

STAGES = {"todo": "To Do", "doing": "In Progress", "review": "Validation", "done": "Done"}
DETECTED = {"key": "DEMO", "language": "en", "stages": STAGES, "ticketTypes": ["Story", "Bug"],
            "sprintField": "customfield_1"}


class ProjectCase(CommandCase):
    def setUp(self):
        super().setUp()
        self.fake.my_titles = ["Add the roles page", "Fix the table of users"]
        self.path = self.home / "projects" / "DEMO.json"

    def run_all(self, *argv):
        """(exit code, stdout, stderr)"""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_main(*argv)
        return code, out, err.getvalue()

    def stored(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def two_review_statuses(self):
        self.fake.workflow = self.fake.workflow[:3] + [{"name": "Costing", "statusCategory": {"key": "indeterminate"}},
                                                       self.fake.workflow[3]]


class ProjectList(ProjectCase):
    def test_a_project_name_is_one_line_of_visible_text_everywhere(self):
        self.fake.names = {"DEMO": "Demo\nready\u202e product"}
        found = json.loads(self.run_all("project", "list", "--json")[1])
        self.assertEqual([p["name"] for p in found if p["key"] == "DEMO"], ["Demo ready product"])

    def test_projects_with_my_recent_tickets_come_first_with_the_count(self):
        self.fake.projects = ["AAA", "DEMO", "OTHER"]
        self.fake.add_ticket("OTHER-1", "mine", project="OTHER")
        self.fake.names = {"DEMO": "Demo product"}
        code, out, _ = self.run_all("project", "list", "--json")
        self.assertEqual(code, 0, out)
        found = json.loads(out)
        self.assertEqual([(p["key"], p["name"]) for p in found],
                         [("DEMO", "Demo product"), ("OTHER", "OTHER project"), ("AAA", "AAA project")])
        self.assertEqual([p["mine"] for p in found], [7, 1, 0])
        self.assertEqual(self.run_all("project", "list")[1].splitlines(), [
            "DEMO       Demo product  (7 recent ticket(s) of yours)",
            "OTHER      OTHER project  (1 recent ticket(s) of yours)",
            "AAA        AAA project"])
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(self.home.exists(), "a read stores nothing")


class ProjectShow(ProjectCase):
    def test_the_first_use_detects_stores_and_says_so_on_stderr(self):
        code, out, err = self.run_all("project", "show", "DEMO", "--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out), {"key": "DEMO", "language": "en", "stages": STAGES, "undecided": [],
                                           "neverMoved": [], "ticketTypes": ["Story", "Bug"], "sprints": True,
                                           "create": {"allowed": True, "reason": None}})
        self.assertIn("project DEMO: settings read from Jira and kept in", err)
        self.assertEqual(self.stored(), DETECTED)
        self.assertEqual(self.fake.writes, [])

    def test_the_second_use_reads_the_file_and_says_nothing(self):
        self.run_all("project", "show", "DEMO")
        self.fake.calls.clear()
        code, out, err = self.run_all("project", "show", "DEMO")
        asked = [p.split("?")[0] for _, p, _ in self.fake.calls]
        self.assertEqual((code, err, asked), (0, "", ["/rest/api/3/mypermissions", "/rest/api/3/project/DEMO"]))
        self.assertEqual(out.splitlines(), [
            "project DEMO", "  language: en",
            "  stages: todo=To Do, doing=In Progress, review=Validation, done=Done",
            "  ticket types: Story, Bug", "  sprints: yes", "  ticket creation: yes"])

    def test_the_modules_of_an_earlier_file_are_ignored_and_left_in_place(self):
        config.write_json(self.path, {**PROJECT, "modules": {"broken": {}}})
        before = self.path.read_bytes()
        code, out, _ = self.run_all("project", "show", "DEMO", "--json")
        self.assertEqual(code, 0, out)
        self.assertNotIn("modules", json.loads(out))
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_project_without_sprints_and_without_a_clear_language(self):
        self.fake.sprints, self.fake.my_titles = [], []
        code, out, _ = self.run_all("project", "show", "DEMO", "--json")
        self.assertEqual(code, 0, out)
        shown = json.loads(out)
        self.assertEqual((shown["sprints"], shown["language"]), (False, None))

    def test_a_project_first_used_between_two_sprints_is_not_left_without_them(self):
        stored = {**{k: v for k, v in DETECTED.items() if k != "sprintField"}, "modules": {"Old": {"epic": "DEMO-1"}}}
        for argv in (["project", "show", "DEMO"], ["sprint", "active", "DEMO"]):
            config.write_json(self.path, stored)
            code, out, err = self.run_all(*argv)
            self.assertEqual(code, 0, out)
            self.assertNotIn("does not use sprints", out)
            self.assertIn("project DEMO now uses sprints: stored in", err)
            self.assertEqual(self.stored(), {**stored, "sprintField": "customfield_1"}, "nothing else changes")
        self.assertEqual(self.fake.writes, [])

    def test_a_project_first_used_between_two_sprints_is_known_to_use_them(self):
        self.fake.sprints, self.fake.past_sprints = [], True
        code, out, _ = self.run_all("project", "show", "DEMO", "--json")
        self.assertEqual((code, json.loads(out)["sprints"]), (0, True))
        code, out, _ = self.run_all("sprint", "active", "DEMO")
        self.assertEqual(code, 2)
        self.assertIn("expected one active sprint, found none", out)

    def test_the_file_of_another_project_is_never_taken_over(self):
        config.write_json(self.path, {**DETECTED, "key": "OTHER"})
        before = self.path.read_bytes()
        for argv in (["project", "show", "DEMO"], ["project", "setup", "DEMO"], ["project", "setup", "DEMO", "--fresh"]):
            code, out, _ = self.run_all(*argv)
            self.assertEqual((code, self.path.read_bytes()), (3, before), argv)
        self.assertIn("is the configuration of project OTHER, not DEMO", out)

    def test_a_project_that_still_has_no_sprint_is_left_as_it_is(self):
        config.write_json(self.path, {k: v for k, v in DETECTED.items() if k != "sprintField"})
        self.fake.sprints, before = [], self.path.read_bytes()
        code, _, err = self.run_all("project", "show", "DEMO")
        self.assertEqual((code, err, self.path.read_bytes()), (0, "", before))

    def test_an_invalid_file_exits_3_and_says_what(self):
        config.write_json(self.path, {k: v for k, v in DETECTED.items() if k != "ticketTypes"})
        code, out, _ = self.run_all("project", "show", "DEMO")
        self.assertEqual(code, 3)
        self.assertIn("ticketTypes", out)

    def test_a_project_that_cannot_be_seen_stores_nothing(self):
        code, out, _ = self.run_all("project", "show", "NOPE")
        self.assertEqual(code, 3)
        self.assertEqual(out, "error: project NOPE: no such project, or you cannot see it\n")
        self.assertFalse(self.home.exists())

    def test_a_key_that_is_not_one_is_a_usage_error_before_any_request(self):
        for argv in (["project", "show", "../x"], ["project", "setup", "demo"], ["sprint", "active", "A/B"],
                     ["epic", "list", "--project", "DEMO OR 1=1"]):
            with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
                self.run_main(*argv)
            self.assertEqual(ctx.exception.code, 1, argv)
        self.assertEqual(self.fake.calls, [])


class PartialStages(ProjectCase):
    """An ambiguous stage is left out and asked about only when a move needs it."""

    ASK = ['error: project DEMO has no status chosen for review, and nothing was moved. Ask which one it is, then run:',
           '  adria project setup DEMO --set "stage.review=Validation"',
           '  adria project setup DEMO --set "stage.review=Costing"',
           '  adria project setup DEMO --set "stage.review=none"']

    def setUp(self):
        super().setUp()
        self.two_review_statuses()
        self.fake.transitions = {"21": "In Progress", "41": "Validation", "51": "Costing", "11": "To Do", "31": "Done"}

    def shown(self):
        code, out, _ = self.run_all("project", "show", "DEMO", "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def test_detection_stores_what_it_can_tell_and_leaves_the_rest_out_without_an_error(self):
        shown = self.shown()
        told = {"todo": "To Do", "doing": "In Progress", "done": "Done"}
        self.assertEqual((shown["stages"], shown["undecided"], shown["neverMoved"]), (told, ["review"], []))
        self.assertEqual(self.stored()["stages"], told)
        for argv in (["sprint", "active", "DEMO"], ["project", "setup", "DEMO"]):
            code, out, _ = self.run_all(*argv)
            self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.writes, [])

    def test_every_ambiguous_stage_is_left_out(self):
        self.fake.workflow.append({"name": "Cancelled", "statusCategory": {"key": "done"}})
        shown = self.shown()
        self.assertEqual((shown["stages"], shown["undecided"]),
                         ({"todo": "To Do", "doing": "In Progress"}, ["review", "done"]))

    def test_the_report_names_the_undecided_stages_as_information(self):
        code, out, _ = self.run_all("project", "setup", "DEMO")
        self.assertEqual(code, 0, out)
        self.assertIn("not decided:\n  project DEMO.stages.review (could be: Validation or Costing)\n", out)
        self.assertNotIn("warnings:", out)
        self.assertEqual(out.splitlines()[-1], "project DEMO: configured")

    def test_the_text_of_project_show_says_what_is_not_decided(self):
        out = self.run_all("project", "show", "DEMO")[1]
        self.assertIn("  stages: todo=To Do, doing=In Progress, done=Done\n  not decided: review\n", out)

    def test_a_move_that_needs_an_undecided_stage_lists_one_command_per_status_and_writes_nothing(self):
        for flags in ([], ["--dry-run"]):
            code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review", *flags)
            self.assertEqual((code, out.splitlines()), (3, self.ASK), flags)
        self.assertEqual(self.fake.writes, [])
        self.assertNotIn("review", self.stored()["stages"])

    def test_the_command_it_prints_settles_it(self):
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "stage.review=Costing")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["stages"]["review"], "Costing")
        code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review")
        self.assertEqual((code, out), (0, "DEMO-5 is in Costing\n"))

    def test_the_status_the_ticket_is_in_is_offered_when_it_can_be_the_stage(self):
        # Jira leaves it out of the transitions, and the user may have moved the ticket by hand
        status = self.fake.issues["DEMO-5"]["fields"]["status"]
        status.update(name="Costing", statusCategory={"key": "indeterminate"})
        self.fake.transitions = {"11": "To Do"}
        offered = lambda: self.run_all("ticket", "move", "DEMO-5", "review")[1]
        self.assertIn('  adria project setup DEMO --set "stage.review=Costing"\n', offered())
        status.update(name="In Progress")          # already the doing stage
        self.assertNotIn("In Progress", offered())
        status.update(name="Closed", statusCategory={"key": "done"})
        self.assertNotIn("Closed", offered())
        self.assertEqual(self.fake.writes, [])

    def test_a_status_name_a_shell_could_run_is_named_without_a_command(self):
        # Bash and PowerShell do not read quotes alike: PowerShell ends a string at a curly one too
        for name in ('Review "$(id)"', "x\u201d; echo no; \u201cy", "x$\u2019; echo no; \u2018y", "a`b", "a\\b", "a!b", "\u201ex",
                     "50% $HOME"):
            self.fake.workflow[3:3] = [{"name": name, "statusCategory": {"key": "indeterminate"}}]
            self.fake.transitions = {"61": name, "41": "Validation"}
            code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review")
            self.assertEqual(code, 3, out)
            commands_shown = [l for l in out.splitlines() if "--set" in l]
            self.assertEqual(commands_shown, ['  adria project setup DEMO --set "stage.review=Validation"',
                                              '  adria project setup DEMO --set "stage.review=none"'], name)
            self.assertIn(f"  no command for the status {name}: a shell could run what its name holds", out.splitlines())

    def test_ordinary_names_in_any_language_get_a_command(self):
        for name in ("Revue d'\u00e9quipe", "Pr\u00eat (SIT) / UAT", "A livrer \u2013 PROD", "R&D: valid\u00e9, 2.1 [bis] + l\u2019avis",
                     "Ready?", "Pre\u0302t"):
            self.fake.workflow[3:3] = [{"name": name, "statusCategory": {"key": "indeterminate"}}]
            self.fake.transitions = {"61": name}
            out = self.run_all("ticket", "move", "DEMO-5", "review")[1]
            self.assertIn(f'  adria project setup DEMO --set "stage.review={name}"', out.splitlines())

    def test_statuses_under_way_come_first_and_those_of_other_stages_are_left_out(self):
        self.fake.workflow[3:3] = [{"name": "To deliver", "statusCategory": {"key": "new"}},
                                   {"name": "Finished", "statusCategory": {"key": "indeterminate"}}]
        self.run_all("project", "show", "DEMO")
        path = config.project_path("DEMO")
        config.write_json(path, {**self.stored(), "stages": {**self.stored()["stages"], "todo": "To Do", "done": "Finished"}})
        self.fake.transitions = {"1": "To deliver", "2": "To Do", "3": "In Progress", "4": "Finished", "5": "Costing"}
        out = self.run_all("ticket", "move", "DEMO-5", "review")[1]
        self.assertEqual([l.split("stage.review=")[1] for l in out.splitlines() if "--set" in l],
                         ['Costing"', 'To deliver"', 'none"'])

    def test_the_name_of_a_sprint_cannot_forge_a_line(self):
        self.fake.sprints = [{"id": 7, "name": "Sprint 7\nstatus: Done", "state": "active"}]
        self.assertEqual(self.run_all("sprint", "active", "DEMO")[1], "Sprint 7 status: Done (7)\n")
        self.fake.sprints = [*self.fake.sprints, {"id": 8, "name": "B\nstatus: Done", "state": "active"}]
        out = self.run_all("sprint", "active", "DEMO")[1]
        self.assertIn("found Sprint 7 status: Done (7), B status: Done (8)", out)

    def test_a_status_name_cannot_forge_a_line(self):
        name = "Costing\nstatus: Done"
        self.fake.workflow[3:3] = [{"name": name, "statusCategory": {"key": "indeterminate"}}]
        config.write_json(config.project_path("DEMO"), {"key": "DEMO", "ticketTypes": ["Story\nstatus: Done"], "language": "en",
                                                        "stages": {**STAGES, "review": name}})
        self.fake.transitions = {"61": name}
        outs = [self.run_all(*argv)[1] for argv in (
            ("project", "show", "DEMO"), ("project", "setup", "DEMO"), ("project", "setup", "DEMO", "--set", "stage.doing=Nope"),
            ("ticket", "move", "DEMO-5", "review", "--dry-run"), ("ticket", "move", "DEMO-5", "review"),
            ("ticket", "move", "DEMO-5", "review"), ("ticket", "mine"), ("branch", "DEMO-5"))]
        for out in outs:
            self.assertFalse([l for l in out.splitlines() if l.startswith("status: Done")], out)

    def test_a_status_whose_category_is_done_or_unknown_is_never_offered(self):
        self.fake.transitions = {"31": "Done", "71": "Nowhere known"}
        code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review")
        self.assertEqual((code, out), (2, "REFUSED, nothing written:\n  Jira offers you no status change on DEMO-5 that could be review\n"))
        self.fake.transitions = {}
        self.assertEqual(self.run_all("ticket", "move", "DEMO-5", "review")[0], 2)
        self.assertEqual(self.fake.writes, [])

    def test_the_ticket_is_checked_before_a_stage_is_asked(self):
        for key, said in (("DEMO-6", "not assigned to you"), ("DEMO-1", "epics are never moved")):
            code, out, _ = self.run_all("ticket", "move", key, "review")
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
        self.assertFalse([p for _, p, _ in self.fake.calls if p.endswith("/transitions")])
        self.assertEqual(self.fake.writes, [])

    def test_an_unreadable_list_of_status_changes_writes_nothing(self):
        for answer in ((200, b"{}"), (200, b"[]"), (200, b"not json"), (500, b"{}"),
                       (200, b'{"transitions": [{"id": "1"}]}')):
            self.fake.intercept = lambda method, path, body, answer=answer: (
                answer if path.endswith("/transitions") else None)
            code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review")
            self.assertEqual(code, 3, (answer, out))
        self.assertEqual(self.fake.writes, [])

    def test_none_stores_that_tickets_are_never_moved_there(self):
        for stage in ("doing", "review"):
            code, out, _ = self.run_all("project", "setup", "DEMO", "--set", f"stage.{stage}=none")
            self.assertEqual(code, 0, out)
            self.assertIn(f"  project DEMO.stages.{stage} = never moved there\n", out)
        shown = self.shown()
        self.assertEqual((shown["undecided"], shown["neverMoved"]), ([], ["doing", "review"]))
        self.assertEqual(shown["stages"], {"todo": "To Do", "done": "Done"})
        self.assertEqual(self.stored()["stages"], {"todo": "To Do", "doing": None, "review": None, "done": "Done"})
        self.fake.calls.clear()
        for flags in ([], ["--dry-run"]):
            code, out, _ = self.run_all("ticket", "move", "DEMO-5", "doing", *flags)
            self.assertEqual((code, out), (2, "REFUSED, nothing written:\n  tickets of DEMO are never moved to doing, "
                                              "as you chose; change it with: adria project setup DEMO --set "
                                              '"stage.doing=<status>"\n'))
        self.assertEqual(self.fake.writes, [])
        self.assertFalse([p for _, p, _ in self.fake.calls if p.endswith("/transitions")])
        self.assertIn("never moved to: doing, review", self.run_all("project", "show", "DEMO")[1])

    def test_never_is_an_answer_that_fresh_keeps(self):
        self.run_all("project", "setup", "DEMO", "--set", "stage.doing=none")
        code, out, _ = self.run_all("project", "setup", "DEMO", "--fresh")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["stages"], {"todo": "To Do", "doing": None, "done": "Done"})
        self.assertIn("  project DEMO.stages.doing = never moved there", out.split("kept:")[1])

    def test_a_status_named_like_doing_is_not_taken_for_review_when_doing_is_never(self):
        self.fake.workflow = [self.fake.workflow[0], self.fake.workflow[1], self.fake.workflow[-1]]
        self.run_all("project", "setup", "DEMO", "--set", "stage.doing=none")
        self.assertNotIn("review", self.stored()["stages"])

    def test_none_is_only_an_answer_for_doing_and_review(self):
        for stage in ("todo", "done", "blocked"):
            code, out, _ = self.run_all("project", "setup", "DEMO", "--set", f"stage.{stage}=none")
            self.assertEqual(code, 3, out)
            self.assertIn("only stage.doing and stage.review take none", out)
        self.assertFalse(self.path.exists())

    def test_a_stored_stage_whose_status_is_now_done_cannot_be_moved_to(self):
        self.run_all("project", "setup", "DEMO", "--set", "stage.review=Validation")
        self.fake.workflow[2] = {"name": "Validation", "statusCategory": {"key": "done"}}
        for flags in ([], ["--dry-run"]):
            code, out, _ = self.run_all("ticket", "move", "DEMO-5", "review", *flags)
            self.assertEqual(code, 2, out)
            self.assertIn("is in the done category; nothing is moved to done", out)
        self.assertEqual(self.fake.writes, [])
        before = self.path.read_bytes()
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "language=fr", "--set", "stage.doing=none")
        self.assertEqual((code, self.path.read_bytes()), (3, before), out)
        self.assertIn("tickets are never moved to done", out)


class ProjectSetup(ProjectCase):
    def test_it_reports_what_it_detected(self):
        code, out, _ = self.run_all("project", "setup", "DEMO")
        self.assertEqual(code, 0, out)
        for line in ("set:", "  project DEMO.ticketTypes = Story, Bug", "  project DEMO.stages.review = Validation",
                     "  project DEMO.sprintField = customfield_1", "  project DEMO.language = en"):
            self.assertIn(line, out)
        self.assertEqual(out.splitlines()[-1], "project DEMO: configured")
        self.assertEqual(self.stored(), DETECTED)

    def test_a_dry_run_writes_nothing(self):
        code, out, _ = self.run_all("project", "setup", "DEMO", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("dry run: nothing is written"))
        self.assertFalse(self.home.exists())

    def test_set_changes_a_stored_stage_and_language_and_keeps_the_rest(self):
        config.write_json(self.path, copy.deepcopy(PROJECT))
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "stage.review=in progress",
                                    "--set", "language=fr")
        self.assertEqual(code, 0, out)
        stored = self.stored()
        self.assertEqual((stored["stages"]["review"], stored["language"]), ("In Progress", "fr"))
        self.assertEqual(stored["modules"], PROJECT["modules"])
        self.assertIn("  project DEMO.stages.doing = In Progress", out.split("kept:")[1])

    def test_without_fresh_stored_values_are_kept(self):
        config.write_json(self.path, {**DETECTED, "ticketTypes": ["Task"], "language": "fr"})
        self.run_all("project", "setup", "DEMO")
        self.assertEqual((self.stored()["ticketTypes"], self.stored()["language"]), (["Task"], "fr"))

    def test_fresh_detects_again(self):
        config.write_json(self.path, {**DETECTED, "ticketTypes": ["Task"], "language": "fr",
                                      "stages": STAGES | {"review": "Old status"}, "modules": {"Demo-App": {}}})
        code, out, _ = self.run_all("project", "setup", "DEMO", "--fresh")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored(), DETECTED | {"modules": {"Demo-App": {}}})
        self.assertIn("  project DEMO.stages.review = Validation", out.split("kept:")[0])

    def test_fresh_removes_what_is_no_longer_detected_and_says_so(self):
        config.write_json(self.path, {**DETECTED, "stages": STAGES | {"blocked": "Blocked"}})
        self.fake.sprints, self.fake.my_titles = [], []
        code, out, _ = self.run_all("project", "setup", "DEMO", "--fresh")
        self.assertEqual(code, 0, out)
        stored = self.stored()
        self.assertNotIn("sprintField", stored)
        self.assertNotIn("language", stored)
        self.assertNotIn("blocked", stored["stages"])
        for line in ("project DEMO.sprints = not used: no open or recent sprint",
                     "project DEMO.language = not set: the recent ticket titles give no clear signal",
                     "project DEMO.stages.blocked = not set"):
            self.assertIn(line, out)

    def test_a_failed_read_does_not_remove_the_stored_language(self):
        config.write_json(self.path, DETECTED)
        self.fake.intercept = lambda method, path, body: (
            (500, b"{}") if body and "ORDER BY created" in body.get("jql", "") else None)
        code, out, _ = self.run_all("project", "setup", "DEMO", "--fresh")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["language"], "en")
        self.assertIn("guess the language", out)

    def test_french_titles_give_a_french_project(self):
        self.fake.my_titles = ["Correction du tableau des certificats", "Ajout de la gestion des roles"]
        self.run_all("project", "setup", "DEMO")
        self.assertEqual(self.stored()["language"], "fr")

    def refused(self, text, *sets):
        code, out, _ = self.run_all("project", "setup", "DEMO", *[a for s in sets for a in ("--set", s)])
        self.assertEqual(code, 3, out)
        self.assertIn(text, out)
        self.assertFalse(self.path.exists())

    def test_a_working_stage_cannot_be_mapped_to_a_done_status(self):
        self.refused("done category", "stage.review=Done")
        self.refused("done category", "stage.doing=done")
        self.refused("must be a status in the done category", "stage.done=Validation")

    def test_bad_sets_are_refused(self):
        self.refused("To Do", "stage.review=Nope")
        self.refused("unknown key", "stage.nope=x")
        self.refused("unknown key", "epic=DEMO-1")
        self.refused("fr or en", "language=project")


class Creation(ProjectCase):
    def shown(self, key="DEMO"):
        code, out, _ = self.run_all("project", "show", key, "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)["create"]

    def listed(self):
        code, out, _ = self.run_all("project", "list", "--json")
        self.assertEqual(code, 0, out)
        return {p["key"]: p["create"] for p in json.loads(out)}

    def test_the_mark_is_stored_and_changed_with_set_and_kept_by_fresh(self):
        for value in ("never", "allowed"):
            code, out, _ = self.run_all("project", "setup", "DEMO", "--set", f"create={value}")
            self.assertEqual(code, 0, out)
            self.assertIn(f"  project DEMO.create = {value}\n", out)
            self.assertEqual(self.stored()["create"], value)
        self.run_all("project", "setup", "DEMO", "--fresh")
        self.assertEqual(self.stored(), DETECTED | {"create": "allowed"})

    def test_the_mark_can_be_set_while_stages_are_undecided(self):
        self.two_review_statuses()
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "create=never")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["create"], "never")
        self.assertNotIn("review", self.stored()["stages"])

    def test_another_value_is_not_stored(self):
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "create=yes")
        self.assertEqual(code, 3, out)
        self.assertIn("expected never or allowed", out)
        self.assertFalse(self.path.exists())

    def test_show_says_whether_a_ticket_can_be_created_and_why_not(self):
        self.assertEqual(self.shown(), {"allowed": True, "reason": None})
        self.assertIn("  ticket creation: yes\n", self.run_all("project", "show", "DEMO")[1])
        self.fake.project_types = {"DEMO": "service_desk"}
        found = self.shown()
        self.assertEqual(found["allowed"], False)
        self.assertIn("is a service desk", found["reason"])
        self.assertIn(f"  ticket creation: no, {found['reason']}\n", self.run_all("project", "show", "DEMO")[1])
        self.run_all("project", "setup", "DEMO", "--set", "create=allowed")
        self.assertEqual(self.shown(), {"allowed": True, "reason": None})
        self.run_all("project", "setup", "DEMO", "--set", "create=never")
        self.assertIn("marked on this machine", self.shown()["reason"])
        self.assertEqual(self.fake.writes, [])

    def test_list_says_it_for_every_project(self):
        self.fake.projects = ["DEMO", "HELP", "LOCKED", "MARKED", "DESK"]
        self.fake.project_types = {"HELP": "service_desk", "DESK": "service_desk"}
        self.fake.cannot_create = {"LOCKED"}
        config.write_json(self.home / "projects" / "MARKED.json", {"key": "MARKED", "create": "never"})
        config.write_json(self.home / "projects" / "DESK.json", {"key": "DESK", "create": "allowed"})
        self.assertEqual(self.listed(), {"DEMO": True, "DESK": True, "HELP": False, "LOCKED": False, "MARKED": False})
        out = self.run_all("project", "list")[1].splitlines()
        self.assertEqual([line.split()[0] for line in out if line.endswith("no ticket creation")],
                         ["HELP", "LOCKED", "MARKED"])
        self.assertFalse([p for _, p, _ in self.fake.calls if "mypermissions" in p], "one search answers for all")
        self.assertEqual(self.fake.writes, [])


class FirstUse(ProjectCase):
    def test_a_move_detects_the_project_then_moves(self):
        code, out, err = self.run_all("ticket", "move", "DEMO-5", "doing")
        self.assertEqual((code, out), (0, "DEMO-5 is in In Progress\n"))
        self.assertIn("settings read from Jira", err)
        self.assertEqual(self.stored(), DETECTED)

    def test_under_dry_run_the_local_file_is_stored_and_jira_is_not_written(self):
        code, out, _ = self.run_all("ticket", "move", "DEMO-5", "doing", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.writes, [])
        self.assertTrue(self.path.exists())

    def test_a_stage_that_is_never_moved_to_is_refused_before_anything_is_read(self):
        code, out, _ = self.run_all("ticket", "move", "DEMO-5", "done")
        self.assertEqual(code, 2)
        self.assertIn("only doing and review", out)
        self.assertEqual(self.fake.calls, [])

    def test_the_active_sprint_of_a_project_seen_for_the_first_time(self):
        code, out, _ = self.run_all("sprint", "active", "DEMO")
        self.assertEqual((code, out), (0, "Sprint 7 (7)\n"))


if __name__ == "__main__":
    unittest.main()
