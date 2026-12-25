"""setup.Git against real throw-away repositories (local only, no network).

The fixture repositories are built once for the whole class, with one `git fast-import` per repository
instead of one process per commit: process start-up is what makes git slow on Windows.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from adria_bt.setup import Git


def git(cwd, *args, stdin=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@test", "-C", str(cwd), *args],
                   check=True, capture_output=True, input=stdin)


def make_repo(folder, remote=None, subjects=()):
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    if remote:
        git(folder, "remote", "add", "origin", remote)
    stream = "".join(f"commit refs/heads/main\ncommitter t <t@test> {1700000000 + i} +0000\n"
                     f"data {len(s.encode())}\n{s}\n\n" for i, s in enumerate(subjects))
    if stream:
        git(folder, "fast-import", "--quiet", stdin=stream.encode())


class Repositories(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.group, cls.bare_root, cls.empty = root / "group", root / "bare-root", root / "empty"
        make_repo(cls.group / "back", "https://user@bitbucket.org/acme/demo-back.git", ["DEMO-1: first", "DEMO-2: second"])
        make_repo(cls.group / "front", "git@bitbucket.org:acme/demo-front.git", ["DEMO-3: third"])
        (cls.group / "docs").mkdir()
        (cls.group / "back" / "src").mkdir()
        git(cls.group / "back", "branch", "feature/DEMO-1-first")
        make_repo(cls.bare_root / "bare")
        cls.empty.mkdir()

    def test_a_folder_that_groups_repositories_yields_each_with_its_history(self):
        repos = Git().repositories(self.group)
        self.assertEqual([(r.path.name, r.remote) for r in repos],
                         [("back", "bitbucket.org/acme/demo-back"), ("front", "bitbucket.org/acme/demo-front")])
        self.assertEqual(repos[0].subjects, ["DEMO-2: second", "DEMO-1: first"], "newest first")

    def test_a_repository_itself_and_a_sub_folder_of_it(self):
        for path in (self.group / "back", self.group / "back" / "src"):
            repos = Git().repositories(path)
            self.assertEqual([r.remote for r in repos], ["bitbucket.org/acme/demo-back"], path)

    def test_a_repository_without_a_remote_or_commits(self):
        repos = Git().repositories(self.bare_root)
        self.assertEqual([(r.remote, r.subjects) for r in repos], [(None, [])])

    def test_branches_include_local_ones(self):
        self.assertIn("feature/DEMO-1-first", Git().repositories(self.group / "back")[0].branches)

    def test_the_checked_out_branch(self):
        self.assertEqual(Git().current_branch(self.group / "back"), "main")
        self.assertEqual(Git().current_branch(self.bare_root / "bare"), "main", "no commit yet")

    def test_branches_and_the_default_branch_from_local_refs(self):
        back = self.group / "back"
        self.assertTrue(Git().has_branch(back, "main"))
        self.assertFalse(Git().has_branch(back, "develop"))
        self.assertIsNone(Git().default_branch(back))
        self.assertIsNone(Git().ahead_behind(back, "main"), "not on the remote")

    def test_the_remote_side_is_read_from_what_was_last_fetched(self):
        root = Path(self.tmp.name) / "synced"
        make_repo(root, "https://bitbucket.org/acme/demo-sync.git", ["DEMO-1: one", "DEMO-2: two", "DEMO-3: three"])
        git(root, "update-ref", "refs/remotes/origin/develop", "main~1")
        git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        git(root, "branch", "develop", "main~2")
        self.assertTrue(Git().has_branch(root, "develop"))
        self.assertEqual(Git().default_branch(root), "develop")
        self.assertEqual(Git().ahead_behind(root, "develop"), (0, 1))
        git(root, "update-ref", "refs/heads/develop", "main")
        self.assertEqual(Git().ahead_behind(root, "develop"), (1, 0))

    def test_no_repository_at_all(self):
        self.assertEqual(Git().repositories(self.empty), [])
        self.assertEqual(Git().repositories(self.empty / "missing"), [])


if __name__ == "__main__":
    unittest.main()
