"""The npx installer decides what to run from what Claude Code reports. Only that decision is tested:
running it for real would change the machine's plugin configuration."""
import json
import shutil
import subprocess
import unittest

from adria_bt import config

SCRIPT = config.ROOT / "npm" / "install.js"
# The installer takes its names from the plugin's manifests, and so do these tests.
MARKET = json.loads((config.ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["name"]
PLUGIN = f"adria-bt@{MARKET}"
LISTED = f"Configured marketplaces:\n\n  ❯ claude-plugins-official\n    Source: GitHub (x/y)\n\n  ❯ {MARKET}\n    Source: GitHub (a/b)\n"


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class Installer(unittest.TestCase):
    def plan(self, source, marketplaces, plugins):
        code = ("const {plan} = require(process.argv[1]);"
                "console.log(JSON.stringify(plan(...JSON.parse(process.argv[2]))))")
        done = subprocess.run(["node", "-e", code, str(SCRIPT), json.dumps([source, marketplaces, plugins])],
                              capture_output=True, text=True, encoding="utf-8", check=True)
        return [" ".join(step) for step in json.loads(done.stdout)]

    def test_first_install_adds_the_marketplace_then_installs(self):
        self.assertEqual(self.plan("owner/repo", "Configured marketplaces:\n\n  ❯ other\n", "Installed plugins:\n"),
                         ["plugin marketplace add owner/repo", f"plugin install {PLUGIN}"])

    def test_second_run_updates_both_instead_of_failing(self):
        self.assertEqual(self.plan("owner/repo", LISTED, f"  ❯ {PLUGIN}\n    Version: 0.1.0\n"),
                         [f"plugin marketplace update {MARKET}", f"plugin update {PLUGIN}"])

    def test_a_marketplace_whose_name_only_contains_ours_is_not_taken_for_it(self):
        steps = self.plan("owner/repo", f"  ❯ {MARKET}-fork\n    Source: GitHub ({MARKET}/other)\n", "")
        self.assertEqual(steps[0], "plugin marketplace add owner/repo")

    def test_the_package_runs_the_installer_and_cannot_be_published_by_accident(self):
        package = json.loads((config.ROOT / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["bin"], {"adria-bt": "npm/install.js"})
        self.assertTrue(package["private"])
        self.assertTrue(SCRIPT.read_text(encoding="utf-8").startswith("#!/usr/bin/env node"))
        self.assertNotIn("dependencies", package)
        self.assertIn(".claude-plugin/", package["files"])  # the installer reads its names from there

    def test_a_source_that_a_shell_would_act_on_is_refused_and_nothing_runs(self):
        for source in ["a/b&echo.X>injected.txt", 'a"b c', "a|b", "a%PATH%b", "a^b", "a<b", "a!b", "--help", "a\nb"]:
            with self.subTest(source=source):
                done = subprocess.run(["node", str(SCRIPT), "--dry-run", "--source", source],
                                      capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("Nothing was run", done.stderr)
                self.assertNotIn("would run", done.stdout)

    def test_an_ordinary_source_is_accepted(self):
        code = ("const {parse} = require(process.argv[1]);"
                "console.log(JSON.stringify(JSON.parse(process.argv[2]).map(s => !parse(['--source', s]).badSource)))")
        sources = ["owner/repo", "C:\\Users\\me\\My Folder\\repo", "../repo", "https://github.com/owner/repo.git",
                   "git@github.com:owner/repo.git", "~/code/repo"]
        done = subprocess.run(["node", "-e", code, str(SCRIPT), json.dumps(sources)],
                              capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(json.loads(done.stdout), [True] * len(sources))


if __name__ == "__main__":
    unittest.main()
