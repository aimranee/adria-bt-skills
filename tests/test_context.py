"""`adria context`: who am I, where am I, what are the rules here. Local files only, never the network."""
import json
import unittest
from unittest import mock

from adria_bt import commands, config, http, setup as S

from .fake_git import FakeGit, backend, frontend
from .test_commands_setup import TOKEN, CommandCase

KEYS = {"site", "ready", "missing", "user", "project", "module", "ticket", "repos"}


class ContextCase(CommandCase):
    def context(self, *extra):
        code, out = self.run_main("context", ".", "--json", *extra)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def configure(self):
        config.save_credentials("jira", "me@test", TOKEN)
        code, out = self.run_main("setup", ".")
        self.assertEqual(code, 0, out)
        self.fake.calls.clear()

    def edit(self, name, change):
        path = self.home / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")


class ReadyFolder(ContextCase):
    def setUp(self):
        super().setUp()
        self.configure()

    def test_the_json_has_the_documented_shape(self):
        ctx = self.context()
        self.assertEqual(set(ctx), KEYS)
        self.assertEqual((ctx["ready"], ctx["missing"]), (True, []))
        self.assertEqual(ctx["user"], {"name": "Me", "role": "dev"})
        self.assertEqual(ctx["module"]["name"], "Demo-App")
        self.assertEqual(ctx["module"]["epic"], "DEMO-1")
        self.assertEqual(set(ctx["module"]), {"name", "titlePrefix", "epic"})
        project = ctx["project"]
        self.assertEqual(set(project), {"key", "language", "stages", "ticketTypes", "sprints"})
        self.assertEqual(project["key"], "DEMO")
        self.assertEqual(list(project["stages"]), list(config.STAGES))
        self.assertIsInstance(project["sprints"], bool)
        self.assertIn("Story", project["ticketTypes"])
        self.assertEqual(ctx["ticket"], {"language": project["language"], "detail": "full"})

    def test_one_repo_entry_per_repository_with_its_conventions(self):
        ctx = self.context()
        self.assertEqual([r["remote"] for r in ctx["repos"]],
                         ["bitbucket.org/acme/demo-backend", "bitbucket.org/acme/demo-frontend"])
        self.assertEqual(ctx["repos"][0], {"remote": "bitbucket.org/acme/demo-backend",
                                           "commit": "{key}: {summary}", "branch": "{type}/{key}-{summary}"})
        for repo in ctx["repos"]:
            self.assertEqual(set(repo), {"remote", "commit", "branch"})

    def test_a_repository_without_a_stored_convention_has_nulls(self):
        self.edit("repos.json", lambda d: d.pop("bitbucket.org/acme/demo-frontend"))
        repo = self.context()["repos"][1]
        self.assertEqual(repo, {"remote": "bitbucket.org/acme/demo-frontend", "commit": None, "branch": None})

    def test_the_profile_language_wins_over_the_project_language(self):
        self.edit("projects/DEMO.json", lambda d: d.update(language="en"))
        self.edit("profile.json", lambda d: d.update(language="fr"))
        ctx = self.context()
        self.assertEqual((ctx["ticket"]["language"], ctx["project"]["language"]), ("fr", "en"))

    def test_without_a_profile_language_the_project_language_is_used(self):
        self.edit("profile.json", lambda d: d.pop("language", None))
        self.edit("projects/DEMO.json", lambda d: d.update(language="fr"))
        ctx = self.context()
        self.assertEqual((ctx["ticket"]["language"], ctx["project"]["language"]), ("fr", "fr"))

    def test_no_language_anywhere_is_null(self):
        self.edit("profile.json", lambda d: d.pop("language", None))
        self.edit("projects/DEMO.json", lambda d: d.pop("language", None))
        ctx = self.context()
        self.assertEqual((ctx["ticket"]["language"], ctx["project"]["language"]), (None, None))

    def test_the_detail_level_comes_from_the_profile(self):
        self.edit("profile.json", lambda d: d.update(ticketDetail="light"))
        self.assertEqual(self.context()["ticket"]["detail"], "light")
        self.edit("profile.json", lambda d: d.pop("ticketDetail"))
        self.assertEqual(self.context()["ticket"]["detail"], "full")

    def test_sprints_follow_the_sprint_field(self):
        self.edit("projects/DEMO.json", lambda d: d.update(sprintField="customfield_10020"))
        self.assertTrue(self.context()["project"]["sprints"])
        self.edit("projects/DEMO.json", lambda d: d.pop("sprintField"))
        self.assertFalse(self.context()["project"]["sprints"])

    def test_the_site_comes_from_the_site_constants(self):
        self.assertEqual(self.context()["site"], config.site()["jira"]["site"])
        self.assertIn(f"site: {config.site()['jira']['site']}", self.run_main("context", ".")[1].splitlines())

    def test_plain_text_is_short_lines_ending_with_ready(self):
        code, out = self.run_main("context", ".")
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "ready")
        self.assertLessEqual(len(lines), 10)
        for text in ("Me", "dev", "DEMO", "Demo-App", "DEMO-1", "demo-backend", "{key}: {summary}"):
            self.assertIn(text, out)
        self.assertNotIn(TOKEN, out)

    def test_the_token_is_never_printed(self):
        for argv in (["context", ".", "--json"], ["context", "."]):
            self.assertNotIn(TOKEN, self.run_main(*argv)[1])


class NotReady(ContextCase):
    def test_an_unconfigured_folder_lists_everything_missing_and_exits_zero(self):
        ctx = self.context()
        self.assertEqual(set(ctx), KEYS)
        self.assertFalse(ctx["ready"])
        self.assertEqual(ctx["missing"], ["jira credentials", "profile", "project and module"])
        self.assertEqual(ctx["user"], {"name": None, "role": None})
        self.assertIsNone(ctx["project"])
        self.assertIsNone(ctx["module"])
        self.assertEqual(ctx["ticket"], {"language": None, "detail": "full"})
        self.assertEqual([(r["commit"], r["branch"]) for r in ctx["repos"]], [(None, None)] * 2)

    def test_the_site_is_given_even_when_not_ready(self):
        self.assertEqual(self.context()["site"], config.site()["jira"]["site"])

    def test_plain_text_ends_with_not_ready_and_the_missing_pieces(self):
        code, out = self.run_main("context", ".")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().splitlines()[-1], "not ready: jira credentials, profile, project and module")

    def test_a_missing_token_alone_makes_it_not_ready(self):
        self.configure()
        (self.home / "credentials.json").unlink()
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"]), (False, ["jira credentials"]))
        self.assertEqual(ctx["module"]["name"], "Demo-App", "what is known is still given")

    def test_a_credentials_file_without_a_jira_entry_means_no_token(self):
        self.configure()
        (self.home / "credentials.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.context()["missing"], ["jira credentials"])

    def test_a_missing_role_is_named(self):
        self.configure()
        self.edit("profile.json", lambda d: d.pop("roles"))
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"], ctx["user"]["role"]), (False, ["role"], None))
        self.assertEqual(ctx["user"]["name"], "Me")

    def test_a_missing_profile_is_named(self):
        self.configure()
        (self.home / "profile.json").unlink()
        ctx = self.context()
        self.assertEqual(ctx["missing"], ["profile", "role"])
        self.assertIsNone(ctx["user"]["name"])

    def test_a_folder_that_is_not_a_repository_has_no_repos_and_says_so(self):
        self.git = FakeGit()
        ctx = self.context()
        self.assertEqual(ctx["repos"], [])
        self.assertIn("git repository", ctx["missing"])

    def test_a_module_for_another_folder_is_not_this_folders_module(self):
        self.configure()
        self.git = FakeGit(S.Repo(backend().path, "bitbucket.org/acme/other", [], []))
        ctx = self.context()
        self.assertIsNone(ctx["module"])
        self.assertIn("project and module", ctx["missing"])

    def test_a_missing_convention_does_not_make_it_not_ready(self):
        self.configure()
        self.edit("repos.json", lambda d: d.clear())
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"]), (True, []))


class UnreadableConfiguration(ContextCase):
    def test_an_invalid_file_exits_3_and_says_which(self):
        self.configure()
        for name in ("profile.json", "repos.json", "projects/DEMO.json", "credentials.json"):
            path = self.home / name
            original = path.read_text(encoding="utf-8")
            path.write_text("{broken", encoding="utf-8")
            code, out = self.run_main("context", ".", "--json")
            self.assertEqual(code, 3, name)
            self.assertIn(name.split("/")[-1], out)
            self.assertNotIn(TOKEN, out)
            path.write_text(original, encoding="utf-8")

    def test_an_invalid_project_config_exits_3(self):
        self.configure()
        self.edit("projects/DEMO.json", lambda d: d.pop("ticketTypes"))
        code, out = self.run_main("context", ".")
        self.assertEqual(code, 3)
        self.assertIn("ticketTypes", out)


class NoNetwork(ContextCase):
    def test_no_http_request_is_made_even_with_a_token_stored(self):
        self.configure()

        def boom(*a, **k):
            raise AssertionError("context made an HTTP request")

        def no_client(*a, **k):
            raise AssertionError("context built a Jira client")

        with mock.patch.object(http, "_urllib_transport", boom), mock.patch("urllib.request.urlopen", boom), \
                mock.patch("socket.create_connection", boom), \
                mock.patch.object(commands, "_connect", no_client), mock.patch.object(commands, "_jira", no_client), \
                mock.patch.object(commands, "Client", no_client):
            for argv in (["context", ".", "--json"], ["context", "."]):
                code, out = self.run_main(*argv)
                self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.calls, [])

    def test_the_token_is_not_read(self):
        self.configure()
        with mock.patch.object(config, "credentials", side_effect=AssertionError("token read")):
            self.assertEqual(self.run_main("context", ".")[0], 0)


class StatusSharesTheChecks(ContextCase):
    def test_status_and_context_name_the_same_missing_pieces(self):
        for prepare in (lambda: None, self.configure):
            prepare()
            status = self.run_main("status", ".")[1].strip().splitlines()[-1]
            missing = self.context()["missing"]
            for piece in missing:
                self.assertIn(piece, status)

    def test_status_still_reports_its_own_extras(self):
        self.configure()
        self.edit("repos.json", lambda d: d.clear())
        out = self.run_main("status", ".")[1]
        self.assertIn("status: not ready", out)
        self.assertIn("demo-backend commit", out)


class Usage(ContextCase):
    def test_the_path_defaults_to_the_current_folder(self):
        seen = []
        real = FakeGit.repositories
        with mock.patch.object(FakeGit, "repositories", lambda s, p: (seen.append(p), real(s, p))[1]):
            self.run_main("context")
            self.run_main("context", "some/folder")
        self.assertEqual(seen, [".", "some/folder"])


if __name__ == "__main__":
    unittest.main()
