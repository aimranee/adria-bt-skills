import json
import os
import tempfile
import unittest
from pathlib import Path

from adria_bt import adf, config

from .fake_jira import PROJECT


class Remotes(unittest.TestCase):
    def test_every_url_form_normalizes_to_host_path(self):
        want = "bitbucket.org/acme/demo-backend"
        for url in ("https://bitbucket.org/acme/demo-backend.git", "https://someone@bitbucket.org/acme/Demo-Backend",
                    "git@bitbucket.org:acme/demo-backend.git", "ssh://git@bitbucket.org/acme/demo-backend.git\n",
                    "bitbucket.org/acme/demo-backend/"):
            self.assertEqual(config.normalize_remote(url), want, url)

    def test_every_bitbucket_cloud_host_is_the_same_repository(self):
        want = "bitbucket.org/acme/demo-backend"
        for url in ("git@ssh.bitbucket.org:acme/demo-backend.git", "git@ssh.bitbucket.org:acme/demo-backend",
                    "ssh://git@ssh.bitbucket.org/acme/demo-backend.git",
                    "ssh://git@altssh.bitbucket.org:443/acme/demo-backend.git",
                    "ssh://git@ssh.bitbucket.org:22/acme/demo-backend",
                    "https://someone:s3cret@bitbucket.org/acme/demo-backend.git",
                    "https://bitbucket.org:443/acme/demo-backend",
                    "git@Bitbucket.org:Acme/Demo-Backend.git",
                    # the forms an earlier version of setup stored
                    "ssh.bitbucket.org/acme/demo-backend", "altssh.bitbucket.org:443/acme/demo-backend"):
            self.assertEqual(config.normalize_remote(url), want, url)

    def test_a_workspace_that_starts_with_a_digit_is_not_a_port(self):
        for url in ("git@bitbucket.org:42acme/demo.git", "git@ssh.bitbucket.org:42acme/demo",
                    "https://bitbucket.org/42acme/demo"):
            self.assertEqual(config.normalize_remote(url), "bitbucket.org/42acme/demo", url)
        self.assertEqual(config.normalize_remote("git@bitbucket.org:2026/demo.git"), "bitbucket.org/2026/demo")

    def test_no_part_of_an_embedded_credential_survives(self):
        for url in ("https://x-token-auth:aaa@bbb@bitbucket.org/acme/demo.git",
                    "https://someone:aaa@bbb@host.test/acme/demo.git"):
            out = config.normalize_remote(url)
            self.assertNotIn("aaa", out, url)
            self.assertNotIn("bbb", out, url)

    def test_a_port_is_not_mistaken_for_an_scp_path(self):
        self.assertEqual(config.normalize_remote("ssh://git@host:7999/acme/demo.git"), "host:7999/acme/demo")

    def test_resolve_finds_the_module_for_one_or_several_repos(self):
        projects = {"DEMO": PROJECT}
        for found in (["bitbucket.org/acme/demo-backend"],
                      ["bitbucket.org/acme/demo-backend", "bitbucket.org/acme/demo-frontend"]):
            cfg, module = config.resolve(found, projects)
            self.assertEqual((cfg["key"], module), ("DEMO", "Demo-App"))

    def test_resolve_refuses_unknown_and_ambiguous_folders(self):
        with self.assertRaises(config.ConfigError):
            config.resolve(["github.com/x/y"], {"DEMO": PROJECT})
        with self.assertRaises(config.ConfigError):
            config.resolve([], {"DEMO": PROJECT})
        other = json.loads(json.dumps(PROJECT))
        other["key"] = "OTHER"
        with self.assertRaises(config.ConfigError):
            config.resolve(["bitbucket.org/acme/demo-backend"], {"DEMO": PROJECT, "OTHER": other})


class UserFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ADRIA_BT_HOME"] = self.tmp.name
        self.addCleanup(os.environ.pop, "ADRIA_BT_HOME")

    def test_credentials_round_trip_and_missing_service(self):
        with self.assertRaises(config.ConfigError):
            config.credentials("jira")
        config.save_credentials("jira", "me@test", "secret")
        self.assertEqual(config.credentials("jira"), ("me@test", "secret"))
        with self.assertRaises(config.ConfigError):
            config.credentials("bitbucket")

    def test_projects_are_loaded_and_validated(self):
        folder = Path(self.tmp.name) / "projects"
        folder.mkdir()
        (folder / "DEMO.json").write_text(json.dumps(PROJECT), encoding="utf-8")
        self.assertEqual(config.project("DEMO")["modules"]["Demo-App"]["epic"], "DEMO-1")
        with self.assertRaises(config.ConfigError):
            config.project("NOPE")
        broken = dict(PROJECT, stages={"todo": "To Do"}, ticketTypes=[])
        (folder / "BAD.json").write_text(json.dumps(broken), encoding="utf-8")
        with self.assertRaises(config.ConfigError) as ctx:
            config.projects()
        self.assertIn("stages missing: doing, review, done", str(ctx.exception))
        self.assertIn("ticketTypes", str(ctx.exception))


class Adf(unittest.TestCase):
    MD = "## What\nThe `reader` stops\nlogging in.\n\n## Acceptance criteria\n- [ ] Views only\n- [x] **No** secrets\n\n- plain bullet"

    def test_markdown_becomes_the_nodes_jira_stores(self):
        doc = adf.from_markdown(self.MD)
        kinds = [n["type"] for n in doc["content"]]
        self.assertEqual(kinds, ["heading", "paragraph", "heading", "taskList", "bulletList"])
        para = doc["content"][1]["content"]
        self.assertEqual(para[1], {"type": "text", "text": "reader", "marks": [{"type": "code"}]})
        self.assertEqual(para[2]["text"], " stops logging in.")
        tasks = doc["content"][3]
        self.assertTrue(tasks["attrs"]["localId"])
        self.assertEqual([t["attrs"]["state"] for t in tasks["content"]], ["TODO", "DONE"])
        ids = [t["attrs"]["localId"] for t in tasks["content"]]
        self.assertEqual(len(set(ids)), 2)

    def test_text_round_trip_keeps_structure(self):
        text = adf.to_text(adf.from_markdown(self.MD))
        self.assertEqual(text, "## What\nThe `reader` stops logging in.\n## Acceptance criteria\n"
                               "- [ ] Views only\n- [x] No secrets\n- plain bullet")

    def test_empty_description(self):
        self.assertEqual(adf.to_text(None), "")


if __name__ == "__main__":
    unittest.main()
