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
        self.assertEqual(json.loads(out), {"key": "DEMO", "language": "en", "stages": STAGES,
                                           "ticketTypes": ["Story", "Bug"], "sprints": True})
        self.assertIn("project DEMO was not configured: detected and stored", err)
        self.assertEqual(self.stored(), DETECTED)
        self.assertEqual(self.fake.writes, [])

    def test_the_second_use_reads_the_file_and_says_nothing(self):
        self.run_all("project", "show", "DEMO")
        self.fake.calls.clear()
        code, out, err = self.run_all("project", "show", "DEMO")
        self.assertEqual((code, err, self.fake.calls), (0, "", []))
        self.assertEqual(out.splitlines(), [
            "project DEMO", "  language: en",
            "  stages: todo=To Do, doing=In Progress, review=Validation, done=Done",
            "  ticket types: Story, Bug", "  sprints: yes"])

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


class Ambiguity(ProjectCase):
    ERROR = ['error: project DEMO: a stage is ambiguous, so nothing is stored. Run one of these:',
             '  stage.review: which status means it is in review?',
             '    adria project setup DEMO --set "stage.review=Validation"',
             '    adria project setup DEMO --set "stage.review=Costing"']

    def test_every_command_that_needs_the_project_fails_with_the_exact_commands(self):
        self.two_review_statuses()
        for argv in (["project", "show", "DEMO"], ["sprint", "active", "DEMO"], ["ticket", "move", "DEMO-5", "doing"],
                     ["ticket", "move", "DEMO-5", "doing", "--dry-run"], ["project", "setup", "DEMO"]):
            code, out, _ = self.run_all(*argv)
            self.assertEqual((code, out.splitlines()), (3, self.ERROR), argv)
            self.assertFalse(self.path.exists(), argv)
        self.assertEqual(self.fake.writes, [])

    def test_the_command_it_prints_settles_it(self):
        self.two_review_statuses()
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "stage.review=Costing")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["stages"]["review"], "Costing")

    def test_what_was_already_set_and_fresh_stay_in_the_commands(self):
        self.two_review_statuses()
        self.run_all("project", "setup", "DEMO", "--set", "stage.review=Costing")
        before = self.path.read_bytes()
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "language=fr", "--fresh")
        self.assertEqual(code, 3)
        self.assertIn('    adria project setup DEMO --set "language=fr" --set "stage.review=Validation" --fresh', out)
        self.assertEqual(self.path.read_bytes(), before)

    def two_ambiguous_stages(self):
        self.two_review_statuses()
        self.fake.workflow.append({"name": "Cancelled", "statusCategory": {"key": "done"}})

    def test_every_ambiguous_stage_is_listed_at_once(self):
        self.two_ambiguous_stages()
        code, out, _ = self.run_all("project", "show", "DEMO")
        self.assertEqual((code, out.splitlines()), (3, [
            "error: project DEMO: a stage is ambiguous, so nothing is stored. Run one of these, with every stage "
            "listed in one command:",
            "  stage.review: which status means it is in review?",
            '    adria project setup DEMO --set "stage.review=Validation"',
            '    adria project setup DEMO --set "stage.review=Costing"',
            "  stage.done: which status means done?",
            '    adria project setup DEMO --set "stage.done=Done"',
            '    adria project setup DEMO --set "stage.done=Cancelled"']))

    def test_several_sets_in_one_call_settle_them_all(self):
        self.two_ambiguous_stages()
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "stage.review=Costing",
                                    "--set", "stage.done=Done", "--set", "language=fr")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored()["stages"], STAGES | {"review": "Costing"})
        self.assertEqual(self.stored()["language"], "fr")

    def test_a_stage_that_depends_on_another_ambiguous_one_is_listed_with_it(self):
        self.fake.workflow = [self.fake.workflow[0], {"name": "Ongoing", "statusCategory": {"key": "indeterminate"}},
                              self.fake.workflow[3]]
        code, out, _ = self.run_all("project", "show", "DEMO")
        self.assertEqual(code, 3, out)
        self.assertIn('--set "stage.doing=Ongoing"', out)
        self.assertIn('--set "stage.review=Ongoing"', out)
        code, out, _ = self.run_all("project", "setup", "DEMO", "--set", "stage.doing=Ongoing",
                                    "--set", "stage.review=Ongoing")
        self.assertEqual(code, 0, out)

    def test_a_status_name_a_shell_would_read_is_quoted(self):
        self.fake.workflow = self.fake.workflow[:2] + [
            {"name": 'Review "$(id)"', "statusCategory": {"key": "indeterminate"}},
            {"name": "QA", "statusCategory": {"key": "indeterminate"}}, self.fake.workflow[3]]
        out = self.run_all("project", "show", "DEMO")[1]
        self.assertIn("""    adria project setup DEMO --set 'stage.review=Review "$(id)"'""", out)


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


class FirstUse(ProjectCase):
    def test_a_move_detects_the_project_then_moves(self):
        code, out, err = self.run_all("ticket", "move", "DEMO-5", "doing")
        self.assertEqual((code, out), (0, "DEMO-5 is in In Progress\n"))
        self.assertIn("detected and stored", err)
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
