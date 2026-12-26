"""adria setup end to end against the fake Jira, the fake MyTime and a fake git. Nothing touches the real home."""
import json
import os
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

from adria_bt import config, setup as S
from adria_bt.jira import Jira
from adria_bt.mytime import MyTime

from .fake_git import BACKEND, FRONTEND, FakeGit, backend, frontend
from .fake_jira import ME, FakeJira
from .fake_mytime import CONSTANTS

TEAM = {"teamId": 1, "nom": "Team A", "responsable": "acc-lead", "membres": [ME, "acc-x"], "projects": ["DEMO"]}


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.settings = Path(self.tmp.name) / "settings.json"
        for name, value in (("ADRIA_BT_HOME", str(self.home)), ("ADRIA_BT_SETTINGS", str(self.settings))):
            os.environ[name] = value
            self.addCleanup(os.environ.pop, name)
        self.fake = FakeJira()
        for i in range(9, 14):
            self.fake.add_ticket(f"DEMO-{i}", f"Demo-App: ticket {i}", parent="DEMO-1")
        self.fake.my_titles = ["Add the roles page", "Fix the table of users"]
        self.fake.mytime.functions["getTeams"] = [TEAM]
        self.git = FakeGit(backend(), frontend())

    def connect(self, dry_run=False):
        self.jira = Jira(self.fake.client(), dry_run=dry_run)
        return self.jira, MyTime(self.fake.client(), CONSTANTS)

    def run_setup(self, *sets, dry_run=False, git=None):
        return S.run(".", list(sets), self.connect, git or self.git, dry_run=dry_run)

    def read(self, *parts):
        return json.loads(self.home.joinpath(*parts).read_text(encoding="utf-8"))

    def files(self):
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob("*") if p.is_file()) if self.home.exists() else []

    def choices(self, report):
        return {c.key: [v for v, _ in c.candidates] for c in report.choices}


class FirstRun(SetupCase):
    def test_everything_is_inferred_and_written(self):
        report = self.run_setup()
        self.assertEqual(report.choices, [], report.render())
        self.assertTrue(report.render().endswith("setup complete"))
        self.assertEqual(self.files(), ["profile.json", "projects/DEMO.json", "repos.json"])
        self.assertEqual(self.read("profile.json"), {
            "accountId": ME, "displayName": "Me", "ticketDetail": "full", "manager": False,
            "teams": [{"name": "Team A", "lead": "acc-lead", "projects": ["DEMO"]}], "roles": {"DEMO": "dev"}})
        self.assertEqual(self.read("projects", "DEMO.json"), {
            "key": "DEMO", "language": "en",
            "stages": {"todo": "To Do", "doing": "In Progress", "review": "Validation", "done": "Done"},
            "ticketTypes": ["Story", "Bug"], "sprintField": "customfield_1",
            "modules": {"Demo-App": {"titlePrefix": "Demo-App", "epic": "DEMO-1", "repos": [BACKEND, FRONTEND]}}})
        self.assertEqual(self.read("repos.json"), {
            BACKEND: {"commit": "{key}: {summary}", "branch": "{type}/{key}-{summary}"},
            FRONTEND: {"commit": "({key}) Demo-App : {summary}", "branch": "{type}/{key}-{summary}"}})
        config.validate_project(self.read("projects", "DEMO.json"))

    def test_the_stored_configuration_resolves_the_folder_afterwards(self):
        self.run_setup()
        cfg, module = config.resolve([BACKEND], config.projects())
        self.assertEqual((cfg["key"], module), ("DEMO", "Demo-App"))

    def test_the_report_says_what_was_set(self):
        text = self.run_setup().render()
        for line in ("set:", "profile.name = Me", "project DEMO.stages.review = Validation",
                     "project DEMO.modules.Demo-App.epic = DEMO-1", f"repos.demo-backend.commit = {{key}}: {{summary}}",
                     "profile.roles.DEMO = dev", "profile.teams = Team A"):
            self.assertIn(line, text)
        self.assertNotIn("kept:", text)

    def test_nothing_is_ever_written_to_jira(self):
        self.run_setup()
        self.assertEqual(self.fake.writes, [])
        self.assertEqual([k for k, _ in self.fake.mytime.invoked], ["getTeams"])


class SecondRun(SetupCase):
    def test_a_rerun_keeps_everything_changes_nothing_and_asks_nothing(self):
        self.run_setup()
        before = {f: (self.home / f).read_bytes() for f in self.files()}
        self.fake.calls.clear()
        report = self.run_setup()
        self.assertEqual({f: (self.home / f).read_bytes() for f in self.files()}, before)
        self.assertEqual(report.choices, [])
        self.assertFalse([s for s in report.set if "protection" not in s], report.set)
        searches = [b["jql"] for m, p, b in self.fake.calls if p == "/rest/api/3/search/jql"]
        self.assertEqual(searches, [], "everything is known: the history is not read again")

    def test_set_overrides_a_kept_value(self):
        self.run_setup()
        self.fake.add_ticket("DEMO-2", "An epic", kind="Epic", level=1)
        report = self.run_setup("epic=DEMO-2", "prefix=Other")
        self.assertEqual(report.choices, [])
        module = self.read("projects", "DEMO.json")["modules"]["Demo-App"]
        self.assertEqual((module["epic"], module["titlePrefix"]), ("DEMO-2", "Other"))
        self.assertEqual(list(self.read("projects", "DEMO.json")["modules"]), ["Demo-App"], "the module keeps its name")

    def test_a_new_repository_is_added_to_the_module(self):
        self.run_setup()
        third = frontend()
        third.remote = "bitbucket.org/acme/demo-admin"
        report = self.run_setup(git=FakeGit(backend(), frontend(), third))
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"]["repos"],
                         [BACKEND, FRONTEND, "bitbucket.org/acme/demo-admin"])
        self.assertIn("demo-admin.commit", report.render())

    def test_what_was_stored_under_the_new_ssh_host_is_kept_and_rewritten(self):
        self.run_setup("commit={key} / {summary}")
        for name in ("repos.json", "projects/DEMO.json"):
            path = self.home / name
            path.write_text(path.read_text(encoding="utf-8").replace("bitbucket.org/", "ssh.bitbucket.org/"),
                            encoding="utf-8")
        self.assertEqual(S.context(".", self.git)["repos"][0]["commit"], "{key} / {summary}")
        self.run_setup()
        self.assertEqual(sorted(self.read("repos.json")), [BACKEND, FRONTEND])
        self.assertEqual(self.read("repos.json")[BACKEND]["commit"], "{key} / {summary}")
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"]["repos"], [BACKEND, FRONTEND])

    def test_a_profile_of_another_account_is_rebuilt(self):
        self.home.mkdir(parents=True)
        (self.home / "profile.json").write_text(json.dumps({"accountId": "acc-other", "displayName": "Other"}))
        report = self.run_setup()
        self.assertEqual(self.read("profile.json")["accountId"], ME)
        self.assertTrue(any("another Jira account" in w for w in report.warnings))


class DryRun(SetupCase):
    @staticmethod
    def without_protection(report):
        return [line for line in report.render().splitlines() if "credentials protection" not in line]

    def test_prints_the_same_report_and_writes_nothing(self):
        real = self.run_setup()
        import shutil
        shutil.rmtree(self.home)
        self.settings.unlink()
        dry = self.run_setup(dry_run=True)
        self.assertEqual(self.without_protection(dry)[1:], self.without_protection(real))
        self.assertTrue(dry.render().startswith("dry run: nothing is written"))
        self.assertFalse(self.home.exists())
        self.assertFalse(self.settings.exists())

    def test_the_jira_object_is_built_in_dry_run_mode(self):
        self.run_setup(dry_run=True)
        self.assertTrue(self.jira.dry_run)
        self.run_setup()
        self.assertFalse(self.jira.dry_run)

    def test_the_protection_line_says_what_would_happen_not_what_happened(self):
        self.settings.write_text('{"a": 1}', encoding="utf-8")
        line = next(l for l in self.run_setup(dry_run=True).render().splitlines() if "credentials protection" in l)
        self.assertIn("would add", line)
        self.assertIn("a backup would be written", line)
        self.assertNotIn("backup written", line)
        real = next(l for l in self.run_setup().render().splitlines() if "credentials protection" in l)
        self.assertIn("added", real)
        self.assertIn("backup written next to it", real)

    def test_leaves_an_existing_settings_file_and_makes_no_backup(self):
        self.settings.write_text('{"a": 1}', encoding="utf-8")
        self.run_setup(dry_run=True)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '{"a": 1}')
        self.assertEqual(os.listdir(self.settings.parent), ["settings.json"])


class Choices(SetupCase):
    def test_several_projects_without_a_winner_ask_for_the_project(self):
        for i in range(20, 24):
            self.fake.add_ticket(f"OTHER-{i}", f"Other: t{i}", project="OTHER")
        git = FakeGit(backend(subjects=["DEMO-9: a", "DEMO-10: b", "OTHER-20: c", "OTHER-21: d"]))
        report = self.run_setup(git=git)
        self.assertEqual(self.choices(report)["project"], ["DEMO", "OTHER"])
        self.assertEqual([c.key for c in report.choices if c.key in ("epic", "prefix")], [], "they follow the project")
        self.assertIn("--set project=DEMO", report.render())
        self.assertIn("setup incomplete: 1 choice(s) left", report.render())
        self.assertNotIn("projects/DEMO.json", self.files())

    def test_set_project_narrows_the_tickets_so_epic_and_prefix_are_inferred(self):
        for i in range(20, 24):
            self.fake.add_ticket(f"OTHER-{i}", f"Other: t{i}", project="OTHER")
        git = FakeGit(backend(subjects=["DEMO-9: a", "DEMO-10: b", "OTHER-20: c", "OTHER-21: d"]))
        report = self.run_setup("project=DEMO", git=git)
        self.assertEqual(report.choices, [], report.render())
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"]["epic"], "DEMO-1")

    def test_no_ticket_keys_at_all_asks_for_project_epic_and_prefix_and_the_repo_templates(self):
        git = FakeGit(backend(subjects=["wip", "fix typo"], branches=["develop"]))
        report = self.run_setup(git=git)
        self.assertEqual([c.key for c in report.choices], ["project", "epic", "prefix", "commit", "branch"])
        self.assertEqual(self.choices(report)["project"], ["DEMO"], "offers the projects of the user's teams")
        text = report.render()
        self.assertIn('--set "epic=<EPIC-KEY>"', text)
        self.assertIn("setup incomplete: 5 choice(s) left", text)

    def test_the_answers_to_those_choices_complete_the_setup(self):
        git = FakeGit(backend(subjects=["wip"], branches=["develop"]))
        report = self.run_setup("project=DEMO", "epic=DEMO-1", "prefix=Demo-App", "commit={key}: {summary}",
                                "branch={type}/{key}", git=git)
        self.assertEqual(report.choices, [], report.render())
        self.assertEqual(self.read("repos.json"), {BACKEND: {"commit": "{key}: {summary}", "branch": "{type}/{key}"}})

    def test_without_a_clear_epic_the_candidates_are_offered(self):
        self.fake.add_ticket("DEMO-2", "Second epic", kind="Epic", level=1)
        self.fake.add_ticket("DEMO-9", "Demo-App: ticket 9", parent="DEMO-2")
        self.fake.add_ticket("DEMO-10", "Demo-App: ticket 10", parent="DEMO-2")
        git = FakeGit(backend(subjects=["DEMO-9: a", "DEMO-10: b", "DEMO-11: c", "DEMO-12: d"]))
        report = self.run_setup(git=git)
        self.assertCountEqual(self.choices(report)["epic"], ["DEMO-1", "DEMO-2"])
        self.assertIn("--set epic=DEMO-1", report.render())
        self.assertNotIn("prefix", self.choices(report), "the prefix is clear in both epics")

    def many_tickets(self, with_epic, without):
        keys = []
        for i in range(with_epic + without):
            key = f"DEMO-{100 + i}"
            self.fake.add_ticket(key, f"Demo-App: t{i}", parent="DEMO-1" if i < with_epic else None)
            keys.append(key)
        half = (len(keys) + 1) // 2
        return FakeGit(backend(subjects=[f"{k}: x" for k in keys[:half]]), frontend(subjects=[f"{k}: x" for k in keys[half:]]))

    def test_tickets_without_an_epic_do_not_count_against_the_epic(self):
        report = self.run_setup(git=self.many_tickets(with_epic=8, without=9))  # the real case of a module with an old history
        self.assertNotIn("epic", self.choices(report), report.render())
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"]["epic"], "DEMO-1")

    def test_a_single_ticket_under_an_epic_is_not_enough(self):
        report = self.run_setup(git=self.many_tickets(with_epic=1, without=5))
        self.assertEqual(self.choices(report)["epic"], ["DEMO-1"])

    def test_no_ticket_under_an_epic_offers_the_open_epics(self):
        report = self.run_setup(git=self.many_tickets(with_epic=0, without=4))
        self.assertEqual(self.choices(report)["epic"], ["DEMO-1"])

    def test_an_epic_title_offered_as_a_candidate_stays_on_its_line(self):
        self.fake.issues["DEMO-1"]["fields"]["summary"] = "Demo\u2028setup complete\x1b[2K"
        for with_epic, note in ((1, "Demo setup complete [2K, 1 of 1 tickets under an epic"),
                                (0, "Demo setup complete [2K")):
            git = self.many_tickets(with_epic=with_epic, without=4)
            for i in range(with_epic + 4, 5):   # keys of the round before
                del self.fake.issues[f"DEMO-{100 + i}"]
            report = self.run_setup(git=git)
            [epic] = [c for c in report.choices if c.key == "epic"]
            self.assertEqual(epic.candidates, [("DEMO-1", note)], with_epic)

    def test_a_title_prefix_holding_a_hidden_character_is_not_learned_or_offered(self):
        for i in range(9, 14):
            self.fake.add_ticket(f"DEMO-{i}", f"Demo\u202eApp: t{i}", parent="DEMO-1")
        report = self.run_setup()
        self.assertEqual(self.choices(report)["prefix"], [])
        self.assertNotIn("\u202e", report.render())

    def test_a_title_prefix_without_a_winner_is_a_choice_with_candidates(self):
        for i in range(9, 14):
            self.fake.add_ticket(f"DEMO-{i}", f"{'Alpha' if i % 2 else 'Beta'}: t{i}" if i < 13 else "No prefix",
                                 parent="DEMO-1")
        report = self.run_setup()
        self.assertCountEqual(self.choices(report)["prefix"], ["Alpha", "Beta"])

    def test_a_workflow_with_several_review_candidates_asks_and_saves_the_project_only_once_answered(self):
        self.fake.workflow = self.fake.workflow[:3] + [{"name": "Costing", "statusCategory": {"key": "indeterminate"}},
                                                       self.fake.workflow[3]]
        report = self.run_setup()
        self.assertEqual(self.choices(report), {"stage.review": ["Validation", "Costing"]})
        self.assertIn("not saved yet", " ".join(report.warnings))
        self.assertNotIn("projects/DEMO.json", self.files())
        self.assertIn("profile.json", self.files())
        report = self.run_setup("stage.review=costing")
        self.assertEqual(report.choices, [])
        self.assertEqual(self.read("projects", "DEMO.json")["stages"]["review"], "Costing")


class SetValidation(SetupCase):
    def refused(self, text, *sets):
        with self.assertRaises(config.ConfigError) as ctx:
            self.run_setup(*sets)
        self.assertIn(text, str(ctx.exception))
        self.assertFalse(self.home.exists(), "a refused --set writes no configuration")
        self.assertFalse(self.settings.exists(), "a refused setup does not touch the settings either")

    def test_project_must_exist(self):
        self.refused("no such project", "project=NOPE")

    def test_epic_must_exist_be_an_epic_and_belong_to_the_project(self):
        self.refused("no such ticket", "epic=DEMO-404")
        self.refused("not an epic", "epic=DEMO-5")
        self.fake.add_ticket("OTHER-1", "An epic", kind="Epic", level=1, project="OTHER")
        self.refused("is in OTHER", "epic=OTHER-1")

    def test_stage_must_be_a_status_of_the_project(self):
        self.refused("To Do", "stage.review=Nope")

    def test_a_working_stage_cannot_be_mapped_to_a_done_status(self):
        self.refused("done category", "stage.review=Done")
        self.refused("done category", "stage.doing=done")
        self.refused("must be a status in the done category", "stage.done=Validation")

    def test_unknown_key_and_unknown_repository(self):
        self.refused("unknown key", "colour=red")
        self.refused("no such repository", "commit:nope={key}: {summary}")

    def test_a_template_can_target_one_repository(self):
        self.run_setup("commit:demo-frontend={key} - {summary}")
        repos = self.read("repos.json")
        self.assertEqual(repos[FRONTEND]["commit"], "{key} - {summary}")
        self.assertEqual(repos[BACKEND]["commit"], "{key}: {summary}")

    def test_preferences(self):
        self.run_setup("language=fr", "detail=light")
        profile = self.read("profile.json")
        self.assertEqual((profile["language"], profile["ticketDetail"]), ("fr", "light"))


class Resilience(SetupCase):
    def test_a_commit_key_that_does_not_exist_in_jira_is_skipped(self):
        git = FakeGit(backend(subjects=BACKEND_WITH_GHOST), frontend())
        report = self.run_setup(git=git)
        self.assertEqual(report.choices, [], report.render())

    def test_prefixes_that_are_not_projects_are_never_searched(self):
        self.run_setup()
        searched = " ".join(b["jql"] for m, p, b in self.fake.calls if p == "/rest/api/3/search/jql")
        self.assertNotIn("UTF-8", searched)

    def test_mytime_failing_does_not_stop_the_setup(self):
        self.fake.mytime.functions.clear()
        report = self.run_setup()
        self.assertEqual(report.choices, [])
        self.assertTrue(any("MyTime could not be read" in w for w in report.warnings), report.warnings)
        profile = self.read("profile.json")
        self.assertNotIn("teams", profile)
        self.assertNotIn("roles", profile)
        self.assertTrue(self.read("projects", "DEMO.json"))
        self.fake.mytime.functions["getTeams"] = [TEAM]
        self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "dev"}, "a later run fills the missing part")

    def test_no_sprints_means_no_sprint_field(self):
        self.fake.sprints = []
        self.run_setup()
        self.assertNotIn("sprintField", self.read("projects", "DEMO.json"))

    def test_french_titles_give_a_french_project(self):
        self.fake.my_titles = ["Correction du tableau des certificats", "Ajout de la gestion des roles"]
        self.run_setup()
        self.assertEqual(self.read("projects", "DEMO.json")["language"], "fr")

    def test_a_folder_without_a_repository_is_an_error(self):
        with self.assertRaises(config.ConfigError):
            self.run_setup(git=FakeGit())

    def test_a_repository_without_a_remote_is_skipped_with_a_warning(self):
        loose = backend()
        loose.remote = None
        report = self.run_setup(git=FakeGit(loose, frontend()))
        self.assertTrue(any("no origin remote" in w for w in report.warnings))
        self.assertEqual(list(self.read("repos.json")), [FRONTEND])


class Roles(SetupCase):
    def test_team_lead_and_manager(self):
        self.fake.mytime.functions["getTeams"] = [dict(TEAM, responsable=ME)]
        self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "team-lead"})

    def test_manager_group_membership_wins(self):
        self.fake.groups[ME] = ["demo-managers"]
        self.run_setup()
        profile = self.read("profile.json")
        self.assertTrue(profile["manager"])
        self.assertEqual(profile["roles"], {"DEMO": "manager"})

    def test_the_project_of_the_folder_gets_a_role_even_when_no_team_lists_it(self):
        self.fake.mytime.functions["getTeams"] = [dict(TEAM, projects=["OTHER"])]
        self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "dev", "OTHER": "dev"})


class CredentialsProtection(SetupCase):
    RULES = property(lambda self: S.deny_rules())

    def deny(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))["permissions"]["deny"]

    def backups(self):
        return [p for p in self.settings.parent.iterdir() if ".bak-" in p.name]

    def test_a_credentials_file_under_the_home_folder_is_written_with_the_home_form(self):
        self.assertEqual(S.credentials_rule(PureWindowsPath("C:/Users/dev/.claude/adria-bt/credentials.json"),
                                            PureWindowsPath("C:/Users/dev")),
                         "Read(~/.claude/adria-bt/credentials.json)")
        self.assertEqual(S.credentials_rule(PureWindowsPath("c:\\users\\DEV\\.claude\\adria-bt\\credentials.json"),
                                            PureWindowsPath("C:\\Users\\dev")),
                         "Read(~/.claude/adria-bt/credentials.json)", "Windows paths compare without case")
        self.assertEqual(S.credentials_rule(PurePosixPath("/home/dev/.claude/adria-bt/credentials.json"),
                                            PurePosixPath("/home/dev")),
                         "Read(~/.claude/adria-bt/credentials.json)")

    def test_a_credentials_file_elsewhere_is_written_as_an_absolute_double_slash_path(self):
        self.assertEqual(S.credentials_rule(PureWindowsPath("D:\\Work\\adria-bt\\credentials.json"),
                                            PureWindowsPath("C:/Users/dev")),
                         "Read(//d/Work/adria-bt/credentials.json)", "lower-case drive letter, no colon")
        self.assertEqual(S.credentials_rule(PureWindowsPath("C:/ProgramData/adria/credentials.json"),
                                            PureWindowsPath("C:/Users/dev")),
                         "Read(//c/ProgramData/adria/credentials.json)")
        self.assertEqual(S.credentials_rule(PurePosixPath("/srv/adria/credentials.json"), PurePosixPath("/home/dev")),
                         "Read(//srv/adria/credentials.json)")
        self.assertEqual(S.credentials_rule(PurePosixPath("/home/devious/credentials.json"), PurePosixPath("/home/dev")),
                         "Read(//home/devious/credentials.json)", "a sibling folder is not under the home")

    def test_the_rule_is_for_the_actual_credentials_path(self):
        self.assertEqual(S.deny_rules(), [S.credentials_rule(self.home.absolute() / "credentials.json", Path.home())])
        self.assertEqual(S.deny_rules(), self.RULES)

    def test_protection_is_reported_only_for_the_rule_of_the_actual_path(self):
        self.settings.write_text(json.dumps({"permissions": {"deny": ["Read(~/.claude/adria-bt/credentials.json)"]}}),
                                 encoding="utf-8")
        with mock.patch.object(S, "deny_rules", lambda: ["Read(//elsewhere/credentials.json)"]):
            self.assertFalse(S.credentials_protected(self.settings))
        self.run_setup()
        self.assertTrue(S.credentials_protected(self.settings))

    def test_creates_the_settings_file_when_there_is_none(self):
        self.run_setup()
        self.assertEqual(self.deny(), self.RULES)

    def test_adds_the_rules_after_a_backup_and_keeps_every_other_key(self):
        original = {"model": "x", "permissions": {"allow": ["Bash(ls)"], "deny": ["Read(.env)"]}, "hooks": {"a": [1]}}
        self.settings.write_text(json.dumps(original), encoding="utf-8")
        self.run_setup()
        now = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(now["permissions"]["deny"], ["Read(.env)", *self.RULES])
        self.assertEqual({k: v for k, v in now.items() if k != "permissions"}, {"model": "x", "hooks": {"a": [1]}})
        self.assertEqual(now["permissions"]["allow"], ["Bash(ls)"])
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(json.loads(self.backups()[0].read_text(encoding="utf-8")), original)

    def test_a_rule_for_another_path_stays_and_the_actual_one_is_added(self):
        self.settings.write_text(json.dumps({"permissions": {"deny": ["Read(//other/credentials.json)"]}}), encoding="utf-8")
        self.run_setup()
        self.assertEqual(self.deny(), ["Read(//other/credentials.json)", *self.RULES])

    def test_a_second_run_adds_nothing_and_makes_no_new_backup(self):
        self.settings.write_text("{}", encoding="utf-8")
        self.run_setup()
        report = self.run_setup()
        self.assertEqual(self.deny(), self.RULES)
        self.assertEqual(len(self.backups()), 1)
        self.assertTrue(any("credentials protection" in k for k in report.kept))

    def refused_untouched(self, content):
        self.settings.write_text(content, encoding="utf-8")
        report = self.run_setup()
        self.assertEqual(self.settings.read_text(encoding="utf-8"), content)
        self.assertFalse(self.backups() or [p for p in self.settings.parent.iterdir() if p.suffix == ".tmp"])
        self.assertTrue(any("left untouched" in w for w in report.warnings), content)
        self.assertEqual(report.choices, [], "the rest of the setup still runs")

    def test_a_settings_file_that_cannot_be_trusted_is_left_untouched_and_reported(self):
        for content in ("{not json", "[]", '"text"', "null",
                        '{"permissions": null}', '{"permissions": "x"}', '{"permissions": []}',
                        '{"permissions": {"deny": "oops"}}', '{"permissions": {"deny": null}}',
                        '{"permissions": {"deny": {}}}',
                        '{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', '{"a": 1e999}', '{"a": [1e999]}',
                        '{"a": 1, "a": 2}', '{"permissions": {"deny": []}, "permissions": {}}',
                        '{"permissions": {"deny": [], "deny": ["x"]}}'):
            with self.subTest(content=content):
                self.refused_untouched(content)

    def test_a_settings_file_that_is_a_symlink_keeps_its_link(self):
        target = self.settings.parent / "dotfiles" / "settings.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"model": "x"}), encoding="utf-8")
        try:
            os.symlink(target, self.settings)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")  # the real-symlink case runs on POSIX; the patched-resolver test below covers the logic everywhere
        self.run_setup()
        self.assertTrue(self.settings.is_symlink(), "the link must survive")
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["permissions"]["deny"], self.RULES)
        self.assertEqual(written["model"], "x")

    def test_the_rules_are_written_at_the_link_target_whatever_the_platform(self):
        target = self.settings.parent / "dotfiles" / "settings.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"model": "x"}), encoding="utf-8")
        with mock.patch.object(S, "_resolve", lambda path: target):
            self.run_setup()
        self.assertFalse(self.settings.exists(), "the link's own path is never replaced by a file")
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual((written["permissions"]["deny"], written["model"]), (self.RULES, "x"))
        self.assertEqual(len(self.backups()), 1)

    def test_a_refused_setup_leaves_the_settings_alone(self):
        self.settings.write_text("{}", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.run_setup("epic=DEMO-404")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{}")
        self.assertEqual(self.backups(), [])

    def test_a_setup_without_credentials_changes_nothing_on_disk(self):
        def no_credentials(dry_run=False):
            raise config.ConfigError("no jira credentials")
        with self.assertRaises(config.ConfigError):
            S.run(".", [], no_credentials, self.git)
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.home.exists())


class AtomicWrites(SetupCase):
    def snapshot(self):
        return {p.relative_to(self.home).as_posix(): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def test_a_failure_while_writing_leaves_the_previous_files_intact_and_no_temp_files(self):
        self.run_setup()
        before = self.snapshot()
        self.fake.add_ticket("DEMO-2", "Another epic", kind="Epic", level=1)
        real_write = config.write_json
        calls = []

        def failing(path, data):
            calls.append(path)
            if len(calls) == 3:
                raise OSError("disk full")
            real_write(path, data)
        with mock.patch.object(config, "write_json", failing), self.assertRaises(OSError):
            self.run_setup("detail=light", "epic=DEMO-2", "commit={key} - {summary}")
        self.assertEqual(len(calls), 3, "the three files were being staged")
        self.assertEqual(self.snapshot(), before)

    def replace_failing_on_the_second_config_file(self):
        real, seen = os.replace, []

        def replace(src, dst):
            if Path(dst).suffix == ".json" and self.home in Path(dst).parents:
                seen.append(dst)
                if len(seen) == 2:
                    raise OSError("locked")
            return real(src, dst)
        return mock.patch.object(S.os, "replace", replace)

    def leftovers(self):
        return [p for p in self.home.rglob("*") if p.suffix in (".tmp", ".prev")] if self.home.exists() else []

    def test_a_failure_while_replacing_restores_every_file_replaced_so_far(self):
        self.run_setup()
        before = self.snapshot()
        self.fake.add_ticket("DEMO-2", "Another epic", kind="Epic", level=1)
        with self.replace_failing_on_the_second_config_file(), self.assertRaises(OSError):
            self.run_setup("detail=light", "epic=DEMO-2", "commit={key} - {summary}")
        self.assertEqual(self.snapshot(), before, "profile.json was replaced first and must be back as it was")
        self.assertEqual(self.leftovers(), [])

    def test_a_failure_while_replacing_on_a_first_run_leaves_no_file_behind(self):
        with self.replace_failing_on_the_second_config_file(), self.assertRaises(OSError):
            self.run_setup()
        self.assertEqual(self.snapshot() if self.home.exists() else {}, {})
        self.assertEqual(self.leftovers(), [])

    def test_a_failure_while_protecting_the_settings_leaves_the_configuration_unwritten(self):
        with mock.patch.object(S, "protect_credentials", side_effect=OSError("read-only")), self.assertRaises(OSError):
            self.run_setup()
        self.assertEqual([f for f in self.home.rglob("*") if f.is_file()] if self.home.exists() else [], [])

    def test_a_successful_run_leaves_no_temp_files(self):
        self.run_setup()
        self.assertEqual(list(self.home.rglob("*.tmp")), [])


class ChangingProject(SetupCase):
    def setUp(self):
        super().setUp()
        self.fake.add_ticket("OTHER-1", "An epic", kind="Epic", level=1, project="OTHER")
        config.save_credentials("jira", "me@test", "not-a-real-token")
        self.run_setup()

    def move(self, *sets, **options):
        return self.run_setup("project=OTHER", "epic=OTHER-1", "prefix=Other-App", *sets, **options)

    def test_the_folder_belongs_to_exactly_one_module_after_its_project_changes(self):
        self.move()
        status = S.status(".", self.git, self.settings)
        self.assertTrue(status.endswith("status: ready"), status)
        cfg, module = config.resolve([BACKEND, FRONTEND], config.projects())
        self.assertEqual((cfg["key"], module), ("OTHER", "Other-App"))

    def test_a_module_left_without_a_repository_is_removed_and_nothing_else_is(self):
        before = self.read("projects", "DEMO.json")
        before["modules"]["Admin"] = {"titlePrefix": "Admin", "epic": "DEMO-1",
                                      "repos": ["bitbucket.org/acme/demo-admin"]}
        config.write_json(self.home / "projects" / "DEMO.json", before)
        report = self.move()
        del before["modules"]["Demo-App"]
        self.assertEqual(self.read("projects", "DEMO.json"), before)
        self.assertIn("project DEMO.modules.Demo-App = removed", report.render())

    def test_only_the_repositories_of_this_folder_leave_the_old_module(self):
        self.move(git=FakeGit(backend()))
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"],
                         {"titlePrefix": "Demo-App", "epic": "DEMO-1", "repos": [FRONTEND]})
        self.assertEqual(config.resolve([BACKEND], config.projects())[0]["key"], "OTHER")
        self.assertEqual(config.resolve([FRONTEND], config.projects())[0]["key"], "DEMO")

    def test_an_unfinished_move_leaves_the_folder_where_it_was(self):
        before = self.read("projects", "DEMO.json")
        report = self.run_setup("project=OTHER")
        self.assertTrue(report.choices)
        self.assertEqual(self.read("projects", "DEMO.json"), before)
        self.assertEqual(config.resolve([BACKEND, FRONTEND], config.projects())[0]["key"], "DEMO")

    def test_a_dry_run_of_the_move_changes_nothing(self):
        before = {f: (self.home / f).read_bytes() for f in self.files()}
        self.move(dry_run=True)
        self.assertEqual({f: (self.home / f).read_bytes() for f in self.files()}, before)

    def test_a_failure_while_replacing_leaves_the_folder_where_it_was(self):
        before = {f: (self.home / f).read_bytes() for f in self.files()}
        real = os.replace

        def replace(source, target):
            if Path(target).name == "DEMO.json":  # the old project's file, replaced after the new one
                raise OSError("locked")
            return real(source, target)
        with mock.patch.object(S.os, "replace", replace), self.assertRaises(OSError):
            self.move()
        self.assertEqual({f: (self.home / f).read_bytes() for f in self.files()}, before)


class Fresh(SetupCase):
    def fresh(self, *sets, dry_run=False, git=None):
        return S.run(".", list(sets), self.connect, git or self.git, dry_run=dry_run, fresh=True)

    def two_review_statuses(self):
        self.fake.workflow = self.fake.workflow[:3] + [{"name": "Costing", "statusCategory": {"key": "indeterminate"}},
                                                       self.fake.workflow[3]]

    def test_a_settled_stage_is_a_choice_again(self):
        self.two_review_statuses()
        self.run_setup("stage.review=Costing")
        again = self.run_setup(dry_run=True)
        self.assertEqual(again.choices, [])
        self.assertIn("project DEMO.stages.review = Costing", again.kept)
        self.assertEqual(self.choices(self.fresh(dry_run=True)), {"stage.review": ["Validation", "Costing"]})

    def two_epics_and_two_prefixes(self):
        """The history splits evenly: DEMO-9 and 10 one way, DEMO-11 and 12 the other, DEMO-13 neither."""
        self.fake.add_ticket("DEMO-2", "Second epic", kind="Epic", level=1)
        for numbers, epic, prefix in (((9, 10), "DEMO-1", "Alpha"), ((11, 12), "DEMO-2", "Beta")):
            for i in numbers:
                self.fake.add_ticket(f"DEMO-{i}", f"{prefix}: t{i}", parent=epic)
        self.fake.add_ticket("DEMO-13", "No prefix")

    def test_a_settled_epic_and_prefix_are_choices_again(self):
        self.two_epics_and_two_prefixes()
        self.run_setup("epic=DEMO-1", "prefix=Alpha")
        again = self.run_setup(dry_run=True)
        self.assertEqual(again.choices, [])
        self.assertIn("project DEMO.modules.Alpha.epic = DEMO-1", again.kept)
        self.assertIn("project DEMO.modules.Alpha.titlePrefix = Alpha", again.kept)
        choices = self.choices(self.fresh(dry_run=True))
        self.assertCountEqual(choices["epic"], ["DEMO-1", "DEMO-2"])
        self.assertCountEqual(choices["prefix"], ["Alpha", "Beta"])

    def store(self, project="DEMO", **values):
        cfg = self.read("projects", f"{project}.json") | values
        config.write_json(self.home / "projects" / f"{project}.json", cfg)

    def test_project_values_are_detected_again_and_compared_with_the_stored_ones(self):
        self.run_setup()
        detected = self.read("projects", "DEMO.json")
        self.store(language="fr", ticketTypes=["Task"], sprintField="customfield_9",
                   stages=detected["stages"] | {"review": "Old status"})
        report = self.fresh()
        self.assertEqual(self.read("projects", "DEMO.json"), detected)
        for line in ("project DEMO.language = en", "project DEMO.ticketTypes = Story, Bug",
                     "project DEMO.sprintField = customfield_1", "project DEMO.stages.review = Validation"):
            self.assertIn(line, report.set)
        for line in ("project DEMO.stages.doing = In Progress", "project DEMO.modules.Demo-App.epic = DEMO-1"):
            self.assertIn(line, report.kept)

    def test_a_stored_value_that_is_no_longer_detected_is_removed_and_said_so(self):
        self.run_setup()
        self.store(stages=self.read("projects", "DEMO.json")["stages"] | {"blocked": "Blocked"})
        self.fake.sprints, self.fake.my_titles = [], []
        report = self.fresh()
        stored = self.read("projects", "DEMO.json")
        self.assertNotIn("sprintField", stored)
        self.assertNotIn("language", stored)
        self.assertNotIn("blocked", stored["stages"])
        for line in ("project DEMO.sprints = not used: no open sprint now",
                     "project DEMO.language = not set: the recent ticket titles give no clear signal",
                     "project DEMO.stages.blocked = not set"):
            self.assertIn(line, report.set)
        again = self.fresh()
        self.assertIn("project DEMO.sprints = not used: no open sprint now", again.kept, "nothing changes any more")
        self.assertFalse([line for line in again.set if line.startswith("project ")], again.set)

    def test_a_failed_read_does_not_remove_the_stored_language(self):
        self.run_setup()
        self.fake.intercept = lambda method, path, body: (
            (500, b"{}") if body and "ORDER BY created" in body.get("jql", "") else None)
        report = self.fresh()
        self.assertEqual(self.read("projects", "DEMO.json")["language"], "en")
        self.assertIn("project DEMO.language = en", report.kept)
        self.assertTrue(any("guess the language" in w for w in report.warnings), report.warnings)

    def test_templates_are_detected_again_from_the_history(self):
        self.run_setup("commit:demo-backend={key} - {summary}")
        report = self.fresh()
        self.assertEqual(self.read("repos.json")[BACKEND]["commit"], "{key}: {summary}")
        self.assertIn("repos.demo-backend.commit = {key}: {summary}", report.set)
        self.assertIn("repos.demo-backend.branch = {type}/{key}-{summary}", report.kept)

    def test_templates_the_history_cannot_give_are_choices_again(self):
        git = FakeGit(backend(subjects=["wip"], branches=["develop"]))
        self.run_setup("project=DEMO", "epic=DEMO-1", "prefix=Demo-App", "commit={key}: {summary}",
                       "branch={type}/{key}", git=git)
        self.assertEqual(self.run_setup(dry_run=True, git=git).choices, [])
        self.assertEqual([c.key for c in self.fresh(dry_run=True, git=git).choices],
                         ["project", "epic", "prefix", "commit", "branch"])

    def snapshot(self):
        return {f: (self.home / f).read_bytes() for f in self.files()}

    def test_an_unfinished_fresh_run_writes_nothing_and_leaves_the_folder_usable(self):
        config.save_credentials("jira", "me@test", "not-a-real-token")
        self.two_epics_and_two_prefixes()
        self.run_setup("epic=DEMO-1", "prefix=Alpha", "commit:demo-backend={key} - {summary}")
        self.store(language="fr")
        before, settings = self.snapshot(), self.settings.read_bytes()
        report = self.fresh("prefix=Alpha", "detail=light")   # only the epic is left open
        self.assertEqual([c.key for c in report.choices], ["epic"])
        self.assertEqual((self.snapshot(), self.settings.read_bytes()), (before, settings))
        self.assertIn("nothing is written: a fresh run saves only when no choice is left; "
                      "run it again with --fresh and every --set together", report.warnings)
        self.assertTrue(S.status(".", self.git, self.settings).endswith("status: ready"))

    def test_a_fresh_dry_run_changes_no_file(self):
        self.run_setup()
        self.store(language="fr", ticketTypes=["Task"])
        before, settings = self.snapshot(), self.settings.read_bytes()
        report = self.fresh(dry_run=True)
        self.assertEqual(report.choices, [], report.render())
        self.assertIn("project DEMO.language = en", report.set)
        self.assertEqual((self.snapshot(), self.settings.read_bytes()), (before, settings))

    def test_other_modules_projects_and_repositories_are_left_alone(self):
        self.run_setup()
        self.fake.add_ticket("DEMO-2", "Admin epic", kind="Epic", level=1)
        for i in (30, 31):
            self.fake.add_ticket(f"DEMO-{i}", f"Admin: t{i}", parent="DEMO-2")
        admin = "bitbucket.org/acme/demo-admin"
        third = backend(subjects=["DEMO-30: a", "DEMO-31: b"], branches=["feature/DEMO-30-a"])
        third.remote = admin
        self.run_setup(git=FakeGit(third))
        other = {"key": "OTHER", "stages": self.read("projects", "DEMO.json")["stages"], "ticketTypes": ["Story"]}
        config.write_json(self.home / "projects" / "OTHER.json", other)
        module = self.read("projects", "DEMO.json")["modules"]["Admin"]
        templates, other_bytes = self.read("repos.json")[admin], (self.home / "projects" / "OTHER.json").read_bytes()

        self.fresh("prefix=Renamed", "commit={key} - {summary}")

        modules = self.read("projects", "DEMO.json")["modules"]
        self.assertEqual(modules["Demo-App"]["titlePrefix"], "Renamed", "the module keeps its name")
        self.assertEqual((sorted(modules), modules["Admin"]), (["Admin", "Demo-App"], module))
        self.assertEqual(self.read("repos.json")[admin], templates)
        self.assertEqual((self.home / "projects" / "OTHER.json").read_bytes(), other_bytes)

    def test_credentials_and_preferences_are_left_alone(self):
        config.save_credentials("jira", "me@test", "not-a-real-token")
        self.run_setup("language=fr", "detail=light")
        credentials = (self.home / "credentials.json").read_bytes()
        profile = self.read("profile.json")
        report = self.fresh()
        self.assertEqual((self.home / "credentials.json").read_bytes(), credentials)
        self.assertEqual(self.read("profile.json"), profile)
        self.assertIn("profile.detail = light", report.kept)

    def test_set_overrides_what_is_detected(self):
        self.two_review_statuses()
        self.run_setup("stage.review=Validation")
        self.fake.add_ticket("DEMO-2", "An epic", kind="Epic", level=1)
        report = self.fresh("epic=DEMO-2", "prefix=Other", "stage.review=costing", "detail=light")
        cfg = self.read("projects", "DEMO.json")
        self.assertEqual((cfg["modules"]["Demo-App"]["epic"], cfg["stages"]["review"]), ("DEMO-2", "Costing"))
        self.assertEqual(self.read("profile.json")["ticketDetail"], "light")
        self.assertIn("project DEMO.modules.Demo-App.epic = DEMO-2", report.set)

    def test_a_refused_set_writes_nothing(self):
        self.run_setup()
        self.store(language="fr")
        before = self.snapshot()
        for bad in ("colour=red", "epic=DEMO-404", "stage.review=Done", "commit:nope={key}", "project=NOPE"):
            with self.subTest(bad=bad):
                with self.assertRaises(config.ConfigError):
                    self.fresh(bad)
                self.assertEqual(self.snapshot(), before)

    def test_a_repository_of_the_module_that_is_not_in_the_folder_stays_in_it(self):
        self.run_setup()
        self.fresh(git=FakeGit(backend()))
        self.assertEqual(self.read("projects", "DEMO.json")["modules"]["Demo-App"]["repos"], [BACKEND, FRONTEND])
        self.assertEqual(self.read("repos.json")[FRONTEND]["commit"], "({key}) Demo-App : {summary}")

    def test_a_folder_detected_in_another_project_moves_there(self):
        self.run_setup()
        self.fake.add_ticket("OTHER-1", "An epic", kind="Epic", level=1, project="OTHER")
        for i in (7, 8):
            self.fake.add_ticket(f"OTHER-{i}", f"Other-App: t{i}", parent="OTHER-1", project="OTHER")
        git = FakeGit(backend(subjects=["OTHER-7: a", "OTHER-8: b"], branches=["feature/OTHER-7-a"]),
                      frontend(subjects=["OTHER-7: a"], branches=["feature/OTHER-7-a"]))
        report = self.fresh(git=git)
        self.assertEqual(report.choices, [], report.render())
        cfg, module = config.resolve([BACKEND, FRONTEND], config.projects())
        self.assertEqual((cfg["key"], module), ("OTHER", "Other-App"))
        self.assertEqual(self.read("projects", "DEMO.json")["modules"], {})


BACKEND_WITH_GHOST = ["DEMO-999: a ghost", "DEMO-12: Say when it locked", "DEMO-11: b", "DEMO-10: c"]


if __name__ == "__main__":
    unittest.main()
