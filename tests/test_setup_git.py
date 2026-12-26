"""setup.Git against real throw-away repositories (local only, no network).

The fixture repositories are built once for the whole class, with one `git fast-import` per repository
instead of one process per commit: process start-up is what makes git slow on Windows.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adria_bt import flow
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


def make_history(folder, commits):
    """A repository with an origin whose refs hold exactly this history. `commits` is [(ref, name, parents)], oldest
    first; `parents` is None, a commit's name, or (first parent, merged one). Each commit's date follows the order."""
    make_repo(folder, "https://bitbucket.org/acme/demo-lines.git")
    stream, marks = "", {}
    for mark, (ref, name, parents) in enumerate(commits, 1):
        marks[name] = mark
        parents = [] if parents is None else [parents] if isinstance(parents, str) else parents
        links = "".join(f"{'merge' if i else 'from'} :{marks[p]}\n" for i, p in enumerate(parents))
        stream += (f"commit {ref}\nmark :{mark}\ncommitter t <t@test> {1700000000 + mark} +0000\n"
                   f"data {len(name)}\n{name}\n{links}\n")
    git(folder, "fast-import", "--quiet", stdin=stream.encode())


DEVELOP, ACME, RELEASE = "develop", "acme/develop", "acme/release/release1.0.4"
DOTTED = "bugfix/v1.2/DEMO-3.fix"
WORKING = "refs/heads/feature/x"


class BaseOfABranch(unittest.TestCase):
    """The distance rule and the recorded base, as `adria base` reads them from real repositories.

        root - d1 - d2 - d3                  origin/develop
                \\  \\- from-develop (cut from d2)
                 |- a1 - a2                  origin/acme/develop      - from-acme
                 |                                                    - updated (then merges d3)
                 |- g1                       origin/globex/develop and origin/globex/release/2 - from-globex
                 \\- early                    cut from d1
        root - r1                            origin/acme/release/release1.0.4
        origin/integration is d3 having merged from-acme
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.repo = Path(cls.tmp.name) / "demo-lines"
        remote, head = "refs/remotes/origin/", "refs/heads/"
        make_history(cls.repo, [
            (remote + DEVELOP, "root", None),
            (remote + RELEASE, "r1", "root"),
            (remote + DEVELOP, "d1", "root"),
            (remote + ACME, "a1", "d1"),
            (remote + ACME, "a2", "a1"),
            (remote + "globex/develop", "g1", "d1"),
            (head + "feature/early", "e1", "d1"),
            (remote + DEVELOP, "d2", "d1"),
            (head + "feature/from-develop", "w1", "d2"),
            (head + "feature/from-acme", "w2", "a2"),
            (head + "feature/from-globex", "w3", "g1"),
            (head + DOTTED, "w4", "a2"),
            (remote + DEVELOP, "d3", "d2"),
            (head + "feature/updated", "w5", "a2"),
            (head + "feature/updated", "update", ("w5", "d3")),
            (remote + "integration", "merge-back", ("d3", "w2"))])
        git(cls.repo, "update-ref", remote + "globex/release/2", remote + "globex/develop")
        git(cls.repo, "symbolic-ref", remote + "HEAD", remote + DEVELOP)

    def on(self, branch, recorded=None):
        """The first line of `adria base` with `branch` checked out."""
        git(self.repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        if recorded:
            git(self.repo, "config", f"branch.{branch}.adriabase", recorded)
            self.addCleanup(git, self.repo, "config", "--unset", f"branch.{branch}.adriabase")
        return flow.bases(Git(), self.repo)[0].removeprefix(f"demo-lines: on {branch} (work), ")

    # this origin has lines besides develop, so every base counted from history is to be confirmed
    FROM_DEVELOP = "base develop, nearest; to confirm, could also be globex/develop, globex/release/2, acme/develop"
    FROM_ACME = "base acme/develop, nearest; to confirm, could also be develop, globex/develop, globex/release/2"

    def test_cut_from_develop(self):
        self.assertEqual(self.on("feature/from-develop"), self.FROM_DEVELOP)

    def test_cut_from_a_shared_branch_with_commits_of_its_own(self):
        self.assertEqual(self.on("feature/from-acme"), self.FROM_ACME)

    def test_merging_develop_into_a_branch_does_not_move_its_base(self):
        self.assertEqual(self.on("feature/updated"), self.FROM_ACME)

    def test_commits_a_branch_took_in_through_a_merge_count_as_contained(self):
        git(self.repo, "symbolic-ref", "HEAD", "refs/heads/feature/from-acme")
        self.assertEqual(Git().distance(self.repo, "integration"), 0)

    def test_a_tie_that_todays_answer_is_part_of(self):
        self.assertEqual(self.on("feature/early"), self.FROM_DEVELOP)

    def test_a_tie_between_two_others(self):
        self.assertEqual(self.on("feature/from-globex"), "no base: globex/develop, globex/release/2 fit equally")

    def test_a_recorded_base(self):
        self.assertEqual(self.on("feature/from-acme", recorded=DEVELOP), "base develop, recorded")

    def test_a_recorded_base_that_origin_no_longer_has(self):
        self.assertEqual(self.on("feature/from-acme", recorded="acme/gone"), self.FROM_ACME)

    def test_dots_and_slashes_in_the_branch_and_the_base(self):
        self.assertEqual(self.on(DOTTED, recorded=RELEASE), f"base {RELEASE}, recorded")

    def test_only_the_repositorys_own_config_records_a_base(self):
        elsewhere = Path(self.tmp.name) / "global-config"
        elsewhere.write_text('[branch "feature/from-acme"]\n\tadriabase = develop\n', encoding="utf-8")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(elsewhere)}):
            self.assertIsNone(Git().recorded_base(self.repo, "feature/from-acme"))

    def test_origins_branches_most_recently_committed_first_without_its_head(self):
        self.assertEqual(Git().origin_branches(self.repo),
                         ["integration", DEVELOP, "globex/develop", "globex/release/2", ACME, RELEASE])

    def test_a_branch_origin_does_not_have_has_no_distance(self):
        self.assertIsNone(Git().distance(self.repo, "acme/gone"))


class GuessedBases(unittest.TestCase):
    """Histories where counting commits points at the wrong branch: the real base is then named to be confirmed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "demo-lines"

    def base(self, *commits):
        """What `adria base` says of feature/x in this history, origin's default branch being develop."""
        remote = "refs/remotes/origin/"
        make_history(self.repo, [(ref if ref.startswith("refs/") else remote + ref, name, parents)
                                 for ref, name, parents in commits])
        git(self.repo, "symbolic-ref", remote + "HEAD", remote + DEVELOP)
        git(self.repo, "symbolic-ref", "HEAD", WORKING)
        return flow.bases(Git(), self.repo)[0].removeprefix("demo-lines: on feature/x (work), ")

    def test_cut_from_a_client_line_then_merged_into_dev(self):
        self.assertEqual(self.base(
            (DEVELOP, "root", None), (DEVELOP, "d1", "root"), (ACME, "a1", "d1"), ("dev", "v1", "d1"),
            (WORKING, "w1", "a1"), ("dev", "merged", ("v1", "w1")), (WORKING, "w2", "w1")),
            "base dev, nearest; to confirm, could also be acme/develop, develop")

    def test_a_fix_cut_from_a_release_then_merged_into_develop(self):
        self.assertEqual(self.base(
            (DEVELOP, "root", None), (DEVELOP, "d1", "root"), ("acme/release1", "r1", "d1"), (DEVELOP, "d2", "d1"),
            (WORKING, "f1", "r1"), (DEVELOP, "merged", ("d2", "f1")), (WORKING, "f2", "f1")),
            "base develop, nearest; to confirm, could also be acme/release1")

    def test_cut_from_a_client_line_that_develop_had_merged_back(self):
        self.assertEqual(self.base(
            (DEVELOP, "root", None), (DEVELOP, "d1", "root"), (ACME, "a1", "d1"), (DEVELOP, "d2", "d1"),
            (DEVELOP, "merged", ("d2", "a1")), (WORKING, "f1", "a1")),
            "base develop, nearest; to confirm, could also be acme/develop")


if __name__ == "__main__":
    unittest.main()
