"""adria setup end to end against the fake Jira and the fake MyTime. It is global: no folder, no project, no git.
Nothing touches the real home."""
import json
import os
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

from adria_bt import config, setup as S
from adria_bt.jira import Jira
from adria_bt.mytime import MyTime

from .fake_jira import ME, FakeJira
from .fake_mytime import CONSTANTS

TEAM = {"teamId": 1, "nom": "Team A", "responsable": "acc-lead", "membres": [ME, "acc-x"], "projects": ["DEMO"]}
PROFILE = {"accountId": ME, "displayName": "Me", "ticketDetail": "full", "manager": False,
           "teams": [{"name": "Team A", "lead": "acc-lead", "projects": ["DEMO"]}],
           "projects": [{"key": "DEMO", "name": "Demo product"}, {"key": "OTHER", "name": "OTHER project"}],
           "roles": {"DEMO": "dev", "OTHER": "dev"}}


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
        self.fake.names = {"DEMO": "Demo product"}
        self.fake.mytime.functions["getTeams"] = [TEAM]

    def connect(self, dry_run=False):
        self.jira = Jira(self.fake.client(), dry_run=dry_run)
        return self.jira, MyTime(self.fake.client(), CONSTANTS)

    def run_setup(self, *sets, dry_run=False):
        return S.run(list(sets), self.connect, dry_run=dry_run)

    def read(self, *parts):
        return json.loads(self.home.joinpath(*parts).read_text(encoding="utf-8"))

    def files(self):
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob("*") if p.is_file()) if self.home.exists() else []


class FirstRun(SetupCase):
    def test_the_profile_is_the_only_file_written_and_holds_who_the_user_is(self):
        report = self.run_setup()
        self.assertTrue(report.render().endswith("setup complete"), report.render())
        self.assertEqual(self.files(), ["profile.json"])
        self.assertEqual(self.read("profile.json"), PROFILE)

    def test_the_report_says_what_was_set_and_names_the_reachable_projects(self):
        text = self.run_setup().render()
        for line in ("set:", "  profile.name = Me", "  profile.detail = full", "  profile.language = project",
                     "  profile.teams = Team A", "  profile.projects = DEMO (Demo product), OTHER (OTHER project)",
                     "  profile.roles = dev: DEMO, OTHER"):
            self.assertIn(line, text)
        self.assertNotIn("kept:", text)
        self.assertNotIn("warnings:", text)

    def test_nothing_is_ever_written_to_jira_and_no_ticket_is_read(self):
        self.run_setup()
        self.assertEqual(self.fake.writes, [])
        self.assertEqual([k for k, _ in self.fake.mytime.invoked], ["getTeams"])
        self.assertFalse([p for _, p, _ in self.fake.calls if "/search/jql" in p])

    def test_reachable_projects_are_read_across_pages(self):
        self.fake.project_page = 1
        self.run_setup()
        self.assertEqual([p["key"] for p in self.read("profile.json")["projects"]], ["DEMO", "OTHER"])


class SecondRun(SetupCase):
    def test_a_rerun_with_nothing_new_changes_nothing(self):
        self.run_setup()
        before = (self.home / "profile.json").read_bytes()
        report = self.run_setup()
        self.assertEqual((self.home / "profile.json").read_bytes(), before)
        self.assertFalse(report.set, report.set)

    def test_what_is_read_from_the_services_is_read_again(self):
        self.run_setup()
        self.fake.projects.append("NEW")
        self.fake.groups[ME] = ["demo-managers"]
        self.fake.mytime.functions["getTeams"] = [dict(TEAM, nom="Team B")]
        report = self.run_setup()
        profile = self.read("profile.json")
        self.assertEqual([p["key"] for p in profile["projects"]], ["DEMO", "NEW", "OTHER"])
        self.assertEqual([t["name"] for t in profile["teams"]], ["Team B"])
        self.assertTrue(profile["manager"])
        self.assertEqual(profile["roles"], {"DEMO": "manager", "NEW": "manager", "OTHER": "manager"})
        self.assertIn("profile.teams = Team B", report.set)

    def test_language_and_detail_are_kept_unless_set(self):
        self.run_setup("language=fr", "detail=light")
        report = self.run_setup()
        profile = self.read("profile.json")
        self.assertEqual((profile["language"], profile["ticketDetail"]), ("fr", "light"))
        self.assertIn("profile.language = fr", report.kept)
        self.assertIn("profile.detail = light", report.kept)

    def test_language_project_removes_the_stored_language(self):
        self.run_setup("language=fr")
        report = self.run_setup("language=project")
        self.assertNotIn("language", self.read("profile.json"))
        self.assertIn("profile.language = project", report.set)
        self.assertIn("profile.language = project", self.run_setup("language=project").kept)

    def test_other_values_of_the_profile_are_left_alone(self):
        config.write_json(self.home / "profile.json", {"accountId": ME, "leaveTickets": {"holiday": "DEMO-9"}})
        self.run_setup()
        self.assertEqual(self.read("profile.json")["leaveTickets"], {"holiday": "DEMO-9"})

    def test_a_profile_of_another_account_is_rebuilt(self):
        config.write_json(self.home / "profile.json", {"accountId": "acc-other", "language": "fr"})
        report = self.run_setup()
        self.assertEqual(self.read("profile.json"), PROFILE)
        self.assertTrue(any("another Jira account" in w for w in report.warnings))

    def test_files_of_an_earlier_version_are_left_untouched(self):
        earlier = {"key": "DEMO", "modules": {"Demo-App": {"titlePrefix": "Demo-App", "epic": "DEMO-1", "repos": []}}}
        config.write_json(self.home / "projects" / "DEMO.json", earlier)
        config.write_json(self.home / "repos.json", {"bitbucket.org/acme/demo-backend": {"commit": "{key} {summary}"}})
        before = {f: (self.home / f).read_bytes() for f in self.files()}
        self.run_setup()
        self.assertEqual({f: (self.home / f).read_bytes() for f in before}, before)


class SoftReads(SetupCase):
    def test_mytime_failing_on_a_first_run_leaves_teams_and_roles_out(self):
        self.fake.mytime.functions.clear()
        report = self.run_setup()
        self.assertTrue(any("MyTime could not be read" in w for w in report.warnings), report.warnings)
        profile = self.read("profile.json")
        self.assertNotIn("teams", profile)
        self.assertNotIn("roles", profile)
        self.assertEqual([p["key"] for p in profile["projects"]], ["DEMO", "OTHER"])
        self.assertTrue(report.render().endswith("setup complete"))

    def test_mytime_failing_later_keeps_the_stored_teams_and_says_so(self):
        self.run_setup()
        self.fake.mytime.functions.clear()
        self.fake.projects.append("NEW")
        report = self.run_setup()
        profile = self.read("profile.json")
        self.assertEqual(profile["teams"], PROFILE["teams"])
        self.assertEqual(profile["roles"], {"DEMO": "dev", "NEW": "dev", "OTHER": "dev"})
        self.assertTrue(any("MyTime could not be read" in w for w in report.warnings), report.warnings)

    def test_groups_that_cannot_be_read_keep_the_stored_manager_and_say_so(self):
        self.fake.groups[ME] = ["demo-managers"]
        self.run_setup()
        self.fake.intercept = lambda method, path, body: (500, b"{}") if "expand=groups" in path else None
        report = self.run_setup()
        self.assertTrue(self.read("profile.json")["manager"])
        self.assertTrue(any("groups" in w for w in report.warnings), report.warnings)

    def test_projects_that_cannot_be_read_stop_the_setup_and_write_nothing(self):
        self.fake.intercept = lambda method, path, body: (500, b"{}") if "/project/search" in path else None
        with self.assertRaises(S.ApiError):
            self.run_setup()
        self.assertEqual(self.files(), [])
        self.assertFalse(self.settings.exists())


class Roles(SetupCase):
    def test_team_lead_only_of_the_teams_projects(self):
        self.fake.mytime.functions["getTeams"] = [dict(TEAM, responsable=ME)]
        report = self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "team-lead", "OTHER": "dev"})
        self.assertIn("profile.roles = dev: OTHER; team-lead: DEMO", report.set)

    def test_manager_group_membership_wins(self):
        self.fake.groups[ME] = ["demo-managers"]
        self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "manager", "OTHER": "manager"})

    def test_a_team_project_the_token_does_not_see_gets_a_role_too(self):
        self.fake.mytime.functions["getTeams"] = [dict(TEAM, projects=["HIDDEN"])]
        self.run_setup()
        self.assertEqual(self.read("profile.json")["roles"], {"DEMO": "dev", "HIDDEN": "dev", "OTHER": "dev"})


class SetValidation(SetupCase):
    def refused(self, text, *sets):
        with self.assertRaises(config.ConfigError) as ctx:
            self.run_setup(*sets)
        self.assertIn(text, str(ctx.exception))
        self.assertFalse(self.home.exists(), "a refused --set writes no configuration")
        self.assertFalse(self.settings.exists(), "a refused setup does not touch the settings either")
        self.assertEqual(self.fake.calls, [])

    def test_project_epic_and_prefix_are_chosen_in_the_spec(self):
        for item in ("project=DEMO", "epic=DEMO-1", "prefix=Shop"):
            self.refused("/adria-bt:spec", item)

    def test_stages_belong_to_the_project(self):
        self.refused("adria project setup KEY", "stage.review=Validation")

    def test_templates_belong_to_the_repository(self):
        for item in ("commit={key}: {summary}", "branch={type}/{key}", "commit:demo-backend={key}: {summary}"):
            self.refused("adria repo set", item)

    def test_unknown_keys_and_values(self):
        self.refused("unknown key", "colour=red")
        self.refused("expected key=value", "language")
        self.refused("fr, en or project", "language=de")
        self.refused("full or light", "detail=medium")


class DryRun(SetupCase):
    @staticmethod
    def without_protection(report):
        return [line for line in report.render().splitlines() if "credentials protection" not in line]

    def test_prints_the_same_report_and_writes_nothing(self):
        dry = self.run_setup(dry_run=True)
        self.assertFalse(self.home.exists())
        self.assertFalse(self.settings.exists())
        self.assertTrue(dry.render().startswith("dry run: nothing is written"))
        real = self.run_setup()
        self.assertEqual(self.without_protection(dry)[1:], self.without_protection(real))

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
        self.assertTrue((self.home / "profile.json").exists(), "the rest of the setup still runs")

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
            self.run_setup("colour=red")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{}")
        self.assertEqual(self.backups(), [])

    def test_a_setup_without_credentials_changes_nothing_on_disk(self):
        def no_credentials(dry_run=False):
            raise config.ConfigError("no jira credentials")
        with self.assertRaises(config.ConfigError):
            S.run([], no_credentials)
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.home.exists())


class AtomicWrites(SetupCase):
    def test_a_failure_while_writing_leaves_the_previous_profile_intact_and_no_temp_file(self):
        self.run_setup()
        before = (self.home / "profile.json").read_bytes()
        with mock.patch.object(S.os, "replace", side_effect=OSError("locked")), self.assertRaises(OSError):
            self.run_setup("detail=light")
        self.assertEqual((self.home / "profile.json").read_bytes(), before)
        self.assertEqual(self.files(), ["profile.json"])

    def test_a_failure_while_protecting_the_settings_leaves_the_configuration_unwritten(self):
        with mock.patch.object(S, "protect_credentials", side_effect=OSError("read-only")), self.assertRaises(OSError):
            self.run_setup()
        self.assertEqual(self.files(), [])


if __name__ == "__main__":
    unittest.main()
