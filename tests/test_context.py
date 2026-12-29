"""`adria context`: who am I, where am I, what are the rules here. Local files only, never the network."""
import json
import unittest
from unittest import mock

from adria_bt import commands, config, http, setup as S

from .fake_git import BACKEND, FRONTEND, FakeGit, backend, frontend
from .test_commands_setup import TOKEN, CommandCase

KEYS = {"site", "ready", "missing", "user", "projects", "ticket", "repos"}


class ContextCase(CommandCase):
    def context(self, *extra):
        code, out = self.run_main("context", ".", "--json", *extra)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def configure(self):
        config.save_credentials("jira", "me@test", TOKEN)
        code, out = self.run_main("setup")
        self.assertEqual(code, 0, out)
        self.fake.calls.clear()

    def edit(self, name, change):
        path = self.home / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")


class ReadyMachine(ContextCase):
    def setUp(self):
        super().setUp()
        self.configure()

    def test_the_json_has_the_documented_shape(self):
        ctx = self.context()
        self.assertEqual(set(ctx), KEYS)
        self.assertEqual((ctx["ready"], ctx["missing"]), (True, []))
        self.assertEqual(ctx["user"], {"name": "Me", "roles": {"DEMO": "dev", "OTHER": "dev"}})
        self.assertEqual(ctx["projects"], [{"key": "DEMO", "name": "DEMO project"},
                                           {"key": "OTHER", "name": "OTHER project"}])
        self.assertEqual(ctx["ticket"], {"language": None, "detail": "full"})

    def test_one_entry_per_repository_with_the_templates_read_from_its_history(self):
        ctx = self.context()
        self.assertEqual(ctx["repos"], [
            {"name": "demo-backend", "remote": BACKEND, "path": "demo-backend",
             "commit": "{key}: {summary}", "branch": "{type}/{key}-{summary}"},
            {"name": "demo-frontend", "remote": FRONTEND, "path": "demo-frontend",
             "commit": "({key}) Demo-App : {summary}", "branch": "{type}/{key}-{summary}"}])
        self.assertFalse((self.home / "repos.json").exists(), "reading the history stores nothing")

    def test_a_stored_template_wins_over_the_history(self):
        config.write_json(self.home / "repos.json", {BACKEND: {"commit": "{key} - {summary}"}})
        repo = self.context()["repos"][0]
        self.assertEqual((repo["commit"], repo["branch"]), ("{key} - {summary}", "{type}/{key}-{summary}"))

    def test_only_keys_of_reachable_projects_count_in_the_history(self):
        self.git = FakeGit(backend(subjects=["NOPE-1: a", "UTF-8: b"], branches=["develop"]))
        repo = self.context()["repos"][0]
        self.assertEqual((repo["commit"], repo["branch"]), (None, None))

    def test_the_language_and_detail_come_from_the_profile(self):
        self.edit("profile.json", lambda d: d.update(language="fr", ticketDetail="light"))
        self.assertEqual(self.context()["ticket"], {"language": "fr", "detail": "light"})

    def test_a_profile_written_before_it_listed_projects_still_works(self):
        self.edit("profile.json", lambda d: (d.pop("projects"), d.update(roles={"DEMO": "dev"})))
        config.write_json(self.home / "projects" / "SIDE.json", {"key": "SIDE", "modules": {}})
        self.git = FakeGit(backend(subjects=["SIDE-1: a", "SIDE-2: b"], branches=["develop"]))
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"]), (True, []))
        self.assertEqual(ctx["projects"], [{"key": "DEMO", "name": None}, {"key": "SIDE", "name": None}])
        self.assertEqual(ctx["repos"][0]["commit"], "{key}: {summary}")

    def test_no_repository_no_project_file_and_no_template_still_leave_it_ready(self):
        self.git = FakeGit()
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"], ctx["repos"]), (True, [], []))

    def test_the_site_comes_from_the_site_constants(self):
        self.assertEqual(self.context()["site"], config.site()["jira"]["site"])
        self.assertIn(f"site: {config.site()['jira']['site']}", self.run_main("context", ".")[1].splitlines())

    def test_plain_text_is_short_lines_ending_with_ready(self):
        code, out = self.run_main("context", ".")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().splitlines()[1:], [
            "user: Me, roles dev: DEMO, OTHER",
            "projects: DEMO, OTHER",
            "tickets: language of each project, detail full",
            "repo demo-backend: commit {key}: {summary}, branch {type}/{key}-{summary}",
            "repo demo-frontend: commit ({key}) Demo-App : {summary}, branch {type}/{key}-{summary}",
            "ready"])

    def test_plain_text_names_a_repository_whose_templates_are_unknown(self):
        self.git = FakeGit(backend(subjects=["wip"], branches=["develop"]), frontend())
        lines = self.run_main("context", ".")[1].splitlines()
        self.assertIn("repo demo-backend: commit unknown, branch unknown", lines)
        self.assertIn("repo demo-frontend: commit ({key}) Demo-App : {summary}, branch {type}/{key}-{summary}", lines)

    def test_the_token_is_never_printed(self):
        for argv in (["context", ".", "--json"], ["context", "."]):
            self.assertNotIn(TOKEN, self.run_main(*argv)[1])


class NotReady(ContextCase):
    def test_an_unconfigured_machine_lists_what_is_missing_and_exits_zero(self):
        ctx = self.context()
        self.assertEqual(set(ctx), KEYS)
        self.assertEqual((ctx["ready"], ctx["missing"]), (False, ["jira credentials", "profile"]))
        self.assertEqual(ctx["user"], {"name": None, "roles": {}})
        self.assertEqual(ctx["projects"], [])
        self.assertEqual(ctx["ticket"], {"language": None, "detail": "full"})
        self.assertEqual([(r["commit"], r["branch"]) for r in ctx["repos"]], [(None, "{type}/{summary}")] * 2,
                         "no project is known yet, so no key is read in the history")

    def test_plain_text_ends_with_not_ready_and_the_missing_pieces(self):
        code, out = self.run_main("context", ".")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().splitlines()[-1], "not ready: jira credentials, profile")

    def test_a_missing_token_alone_makes_it_not_ready(self):
        self.configure()
        (self.home / "credentials.json").unlink()
        ctx = self.context()
        self.assertEqual((ctx["ready"], ctx["missing"]), (False, ["jira credentials"]))
        self.assertEqual(ctx["user"]["name"], "Me", "what is known is still given")

    def test_a_credentials_file_without_a_jira_entry_means_no_token(self):
        self.configure()
        (self.home / "credentials.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.context()["missing"], ["jira credentials"])

    def test_a_missing_profile_is_named(self):
        self.configure()
        (self.home / "profile.json").unlink()
        ctx = self.context()
        self.assertEqual(ctx["missing"], ["profile"])
        self.assertIsNone(ctx["user"]["name"])


class UnreadableConfiguration(ContextCase):
    def test_an_invalid_file_exits_3_and_says_which(self):
        self.configure()
        config.write_json(self.home / "repos.json", {})
        for name in ("profile.json", "repos.json", "credentials.json"):
            path = self.home / name
            original = path.read_text(encoding="utf-8")
            path.write_text("{broken", encoding="utf-8")
            code, out = self.run_main("context", ".", "--json")
            self.assertEqual(code, 3, name)
            self.assertIn(name, out)
            self.assertNotIn(TOKEN, out)
            path.write_text(original, encoding="utf-8")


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


class Status(ContextCase):
    def test_status_and_context_name_the_same_missing_pieces(self):
        for prepare in (lambda: None, self.configure):
            prepare()
            status = self.run_main("status", ".")[1].strip().splitlines()[-1]
            for piece in self.context()["missing"]:
                self.assertIn(piece, status)

    def test_a_configured_machine_is_ready_and_shows_where_each_template_comes_from(self):
        self.configure()
        config.write_json(self.home / "repos.json", {BACKEND: {"commit": "{key} - {summary}"}})
        code, out = self.run_main("status", ".")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().splitlines(), [
            "jira credentials: stored for me@test",
            "credentials protection: on",
            "profile: Me, detail full, language of each project",
            "roles: dev: DEMO, OTHER",
            "projects: DEMO, OTHER",
            "  demo-backend commit: {key} - {summary} (stored)",
            "  demo-backend branch: {type}/{key}-{summary} (from the history)",
            "  demo-frontend commit: ({key}) Demo-App : {summary} (from the history)",
            "  demo-frontend branch: {type}/{key}-{summary} (from the history)",
            "status: ready"])
        self.assertNotIn(TOKEN, out)

    def test_a_missing_template_or_repository_does_not_make_it_not_ready(self):
        self.configure()
        self.git = FakeGit(backend(subjects=["wip"], branches=["develop"]))
        out = self.run_main("status", ".")[1]
        self.assertIn("  demo-backend commit: no commit template (run: adria repo set --repo demo-backend "
                      "--commit TEMPLATE)", out)
        self.assertIn("  demo-backend branch: no branch template (run: adria repo set --repo demo-backend "
                      "--branch TEMPLATE)", out)
        self.assertTrue(out.strip().endswith("status: ready"), out)
        self.git = FakeGit()
        out = self.run_main("status", "some/folder")[1]
        self.assertIn("folder: no git repository with an origin remote in some/folder", out)
        self.assertTrue(out.strip().endswith("status: ready"), out)

    def test_the_credentials_protection_is_part_of_status_only(self):
        self.configure()
        self.settings.unlink()
        self.assertTrue(self.context()["ready"])
        self.assertEqual(self.run_main("status", ".")[1].strip().splitlines()[-1],
                         "status: not ready, missing credentials protection; run adria setup")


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
