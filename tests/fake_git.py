"""A stand-in for setup.Git: repositories with a canned history, no git process."""
from pathlib import Path

from adria_bt.setup import Repo

BACKEND = "bitbucket.org/acme/demo-backend"
FRONTEND = "bitbucket.org/acme/demo-frontend"

BACKEND_SUBJECTS = ["Merged in feature/DEMO-9-eseal (pull request #3)", "DEMO-12: Say when it locked",
                    "DEMO-11: Restore the pause", "DEMO-10: Merge feature/invite", "UTF-8: handle accents", "wip"]
FRONTEND_SUBJECTS = ["(DEMO-13) Demo-App : Correction du tableau", "(DEMO-13) Demo-App : Ajout du filtre",
                     "(DEMO-12) Demo-App : Affichage des roles", "(feature/Demo-App: sprint28/DEMO-9): odd one out"]


def backend(**changes):
    return Repo(Path("demo-backend"), BACKEND, changes.get("subjects", BACKEND_SUBJECTS),
                changes.get("branches", ["develop", "master", "origin", "feature/DEMO-9-eseal", "feature/DEMO-8-invite"]))


def frontend(**changes):
    return Repo(Path("demo-frontend"), FRONTEND, changes.get("subjects", FRONTEND_SUBJECTS),
                changes.get("branches", ["develop", "origin/bugfix/DEMO-4-columns", "origin/feature/DEMO-3-roles"]))


class FakeGit:
    """Branch state is keyed by the repository folder's name; a test sets only what it needs."""

    def __init__(self, *repos):
        self.repos = list(repos)
        self.on = {}              # {folder: checked out branch}; absent: detached
        self.heads = {}           # {folder: what origin/HEAD names}
        self.sync = {}            # {folder: (ahead, behind)} of the checked out branch; absent: not on the remote
        self.origin = {}          # {folder: origin's branches, newest first}; absent: every branch of the repository
        self.ahead = {}           # {folder: {origin branch: commits of HEAD it does not contain}}; absent: 0
        self.recorded = {}        # {folder: {branch: the base recorded in its git config}}
        self.counted = []         # the origin branches a distance was asked for

    def repositories(self, path):
        return self.repos

    def current_branch(self, folder):
        return self.on.get(folder.name)

    def has_branch(self, folder, name):
        branches = next(r.branches for r in self.repos if r.path == folder)
        return name in branches or f"origin/{name}" in branches

    def default_branch(self, folder):
        return self.heads.get(folder.name)

    def ahead_behind(self, folder, branch):
        return self.sync.get(folder.name)

    def origin_branches(self, folder):
        if folder.name in self.origin:
            return self.origin[folder.name]
        branches = next(r.branches for r in self.repos if r.path == folder)
        return [b.removeprefix("origin/") for b in branches if b not in ("origin", "HEAD")]

    def distance(self, folder, name):
        self.counted.append(name)
        return self.ahead.get(folder.name, {}).get(name, 0)

    def recorded_base(self, folder, branch):
        return self.recorded.get(folder.name, {}).get(branch)

    def user_email(self):
        return "dev@test"
