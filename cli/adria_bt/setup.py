"""What adria knows about the user, a Jira project, an epic and a repository, worked out from Jira, MyTime and git.

The first half is pure functions (no network, no files) so each rule can be tested alone.
The second half reads the services and the local files, by scope:
  the user        `setup`: profile.json and one deny rule in the user's Claude settings that keeps the credentials
                  file away from the agent
  a Jira project  detected at its first use into projects/<KEY>.json, changed by `project setup`
  an epic         `epic list` offers them; none is stored: the spec and the ticket plan carry the choice
  a repository    templates read from its history when needed; repos.json holds only what `repo set` stored
  a folder        `status` and `context`, from local files and local git only
"""
import copy
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import webbrowser
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import config
from .config import MOVABLE_STAGES, PROJECT_KEY_RE, ConfigError, normalize_remote
from .http import ApiError
from .jira import (DONE_CATEGORY, HIDDEN_CATEGORIES, PREFIX_MAX, RECENT_TICKETS, TICKET_FIELDS, Refused,
                   creation_refusal, printable, visible)
from .mytime import MyTimeError

TOKEN_URL = "https://id.atlassian.com/manage-profile/security/api-tokens"
# the two likely causes of a 401: the token page also makes scoped tokens, which the site's own address refuses
TOKEN_HINT = ('check that the email is the one you sign in to Jira with and that the token was made with '
              '"Create API token", not "with scopes"')
CHANGE_WORDS = ("feature", "feat", "fix", "bugfix", "hotfix", "refactor", "chore", "docs", "test")
IGNORED_BRANCHES = ("main", "master", "develop", "HEAD", "origin")
PLACEHOLDERS = ("key", "type", "sprint", "summary")
STAGE_NAMES = config.STAGES + ("blocked",)
MIN_TOKEN, MAX_TOKEN = 20, 500   # an API token is one line of this length; anything else is not one
EMAIL_RE = re.compile(r"[\w.%+'-]+@[\w-]+(?:\.[\w-]+)*")   # printed into a command line, so nothing a shell reads
HISTORY_COMMITS = 300
KEYS_PER_REPO = 10   # the newest distinct tickets of each repository: its current epic and prefix, not its oldest
VOTE_WINDOW = 40   # only the newest commits vote: a repository's current convention, not its oldest
TEMPLATE_MAX = 120   # characters in a commit or branch template, placeholders included
TEMPLATE_VOTES = 2   # how many commits or branches must agree before their form is taken as the convention

TYPE_RE = re.compile(r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % "|".join(CHANGE_WORDS))
SPRINT_RE = re.compile(r"(?<![A-Za-z])sprint\d+")
ANY_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]+)-\d+(?![A-Za-z0-9])")
MERGE_RE = re.compile(r"^(Merged in |Merge (branch|pull request|remote-tracking branch|tag) )")
MERGED_BRANCH_RES = (re.compile(r"^Merged in (\S+) \(pull request"),
                     re.compile(r"^Merge pull request #\d+ from [^/\s]+/(\S+)"),
                     re.compile(r"^Merge (?:remote-tracking )?branch '(?:origin/)?([^']+)'"))
KEYLESS_BRANCH_RE = re.compile(r"^(?:%s)([/_-])(.+)$" % "|".join(CHANGE_WORDS))

FRENCH = set("le la les des du de une et pour sur dans avec par pas au aux ce cette qui est sont ajout correction "
             "mise création creation modification affichage gestion suppression".split())
ENGLISH = set("the and for with of to in on is are add fix update create when from an not support remove "
              "show use".split())


# =====================================================================================================
# Pure inference
# =====================================================================================================

def key_pattern(project_keys):
    """A regex for ticket keys of these projects only, standing alone in the text. None when no project."""
    if not project_keys:
        return None
    alternatives = "|".join(re.escape(k) for k in sorted(project_keys, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9])(?:%s)-\d+(?![A-Za-z0-9])" % alternatives)


def _shape(text, key_re):
    """The structural part of a commit or branch: key, change word and sprint become placeholders."""
    text = key_re.sub("{key}", text, count=1)
    text = TYPE_RE.sub("{type}", text, count=1)
    return SPRINT_RE.sub("sprint{sprint}", text, count=1)


def is_merge(subject):
    return bool(MERGE_RE.match(subject))


def merged_branches(subjects):
    """Branch names that merge commit subjects mention, in order."""
    found = []
    for subject in subjects:
        for pattern in MERGED_BRANCH_RES:
            m = pattern.match(subject)
            if m:
                found.append(m.group(1))
                break
    return found


def commit_template(subject, key_re):
    """`DEMO-12: Say it` -> `{key}: {summary}`. None when the subject has no key of a known project
    or nothing after it. The summary starts after the first colon that follows the key within two words,
    else right after the key and its closing brackets and dashes."""
    m = key_re.search(subject) if key_re else None
    if not m:
        return None
    tail = subject[m.end():]
    colon = re.search(r"\s*:\s", tail)
    if colon and len(tail[:colon.start()].split()) <= 2:
        head_end = m.end() + colon.end()
    else:
        head_end = m.end() + len(re.match(r"[\s)\]\-–—:]*", tail).group())
    head, summary = subject[:head_end], subject[head_end:]
    return _shape(head, key_re) + "{summary}" if summary.strip() else None


def branch_template(name, key_re):
    """`feature/DEMO-12-say-it` -> `{type}/{key}-{summary}`. Without a key, only a leading change word
    gives a template (`feature/invite-role` -> `{type}/{summary}`)."""
    name = re.sub(r"^origin/", "", name.strip())
    if name in IGNORED_BRANCHES:
        return None
    m = key_re.search(name) if key_re else None
    if m:
        rest = name[m.end():]
        sep = re.match(r"[-_/ .:]*", rest).group()
        return _shape(name[:m.end()], key_re) + sep + ("{summary}" if rest[len(sep):] else "")
    m = KEYLESS_BRANCH_RE.match(name)
    return TYPE_RE.sub("{type}", name[:m.start(2)], count=1) + "{summary}" if m else None


def vote(templates):
    """The most frequent template; a tie goes to the first seen. None when no template is seen TEMPLATE_VOTES times:
    nobody confirms an inferred convention, so one commit is not one."""
    counts = Counter(templates)
    best, seen = counts.most_common(1)[0] if counts else (None, 0)
    return best if seen >= TEMPLATE_VOTES else None


def is_convention(kind, template):
    """Whether a template read from the history may be used and shown with nobody having confirmed it. Commit subjects
    are written by anyone, and the template goes into the agent's context and into commands: it holds the known
    placeholders only, no hidden character, and no more fixed text than a title prefix. Longer is a sentence."""
    if not template:
        return False
    try:
        check_template(kind, template)
    except ConfigError:
        return False
    return len(re.sub(r"\{\w+\}", "", template)) <= PREFIX_MAX


def repo_commit_template(subjects, key_re):
    # a subject counts once: the same commit picked onto another branch is not a second example
    return vote(t for s in dict.fromkeys(subjects[:VOTE_WINDOW])
                if not is_merge(s) and is_convention("commit", t := commit_template(s, key_re)))


def repo_branch_template(subjects, branches, key_re):
    # one vote per branch, whether it is local, on origin, named by its merge commit or all three
    names = dict.fromkeys(n.strip().removeprefix("origin/")
                          for n in list(branches) + merged_branches(subjects[:VOTE_WINDOW]))
    return vote(t for n in names if is_convention("branch", t := branch_template(n, key_re)))


def rank(values):
    """[(value, count)], most common first, ties in order of first appearance."""
    return Counter(values).most_common()


def title_prefix(summary):
    head, colon, _ = summary.partition(":")
    head = head.strip()
    return head if colon and head and head == printable(head) and len(head) <= PREFIX_MAX else None


@dataclass
class Ticket:
    key: str
    project: str
    summary: str
    epic: str = None
    epic_summary: str = ""


def normalize_ticket(raw):
    f = raw["fields"]
    parent = f.get("parent")
    epic = None
    if parent and f.get("issuetype", {}).get("hierarchyLevel") != -1:
        level = ((parent.get("fields") or {}).get("issuetype") or {}).get("hierarchyLevel", 1)
        epic = parent["key"] if level == 1 else None
    return Ticket(raw["key"], f["project"]["key"], f.get("summary") or "", epic,
                  ((parent or {}).get("fields") or {}).get("summary", "") if epic else "")


@dataclass
class Choice:
    key: str                                  # the `--set` key that settles it
    what: str
    candidates: list = field(default_factory=list)   # [(value, note)]


def canonical_status(statuses, name):
    """The project's own spelling of a status; ConfigError when it does not exist."""
    for s in statuses:
        if s["name"].lower() == name.strip().lower():
            return s["name"]
    raise ConfigError(f"status {name!r} does not exist in the project; it has: "
                      + ", ".join(printable(s["name"]) for s in statuses))


def infer_stages(statuses, fixed):
    """-> ({stage: status}, [Choice]). `fixed` holds stages already decided (kept or forced).
    todo is the status in category new, done the one in category done; among in-progress ones, doing is
    named like 'in progress' or 'en cours', blocked like 'block' or a word starting 'bloqu', and a single remaining one is review."""
    by_category = {c: [s["name"] for s in statuses if s["category"] == c] for c in ("new", "indeterminate", "done")}
    progress = by_category["indeterminate"]
    stages, choices = dict(fixed), []

    def settle(stage, candidates, fallback, what):
        if stage in stages:
            return
        if len(candidates) == 1:
            stages[stage] = candidates[0]
        else:
            choices.append(Choice(f"stage.{stage}", what, [(c, "") for c in (candidates or fallback)]))

    settle("todo", by_category["new"], [s["name"] for s in statuses], "which status means to do?")
    named = [s for s in progress if re.search(r"in progress|en cours", s, re.I)]
    settle("doing", named, progress, "which status means someone is working on it?")
    if "blocked" not in stages:
        blocked = [s for s in progress if re.search(r"block|\bbloqu", s, re.I)]
        if len(blocked) == 1:
            stages["blocked"] = blocked[0]
    # never moved to doing: the status named like it is still not the one that means review
    never_doing = "doing" in stages and stages["doing"] is None
    taken = {stages.get("doing"), stages.get("blocked"), *(named if never_doing else [])}
    remaining = [s for s in progress if s not in taken]
    # until doing is told, no status is "the one that remains": both are left undecided
    told = bool(stages.get("doing")) or never_doing and bool(named)
    settle("review", remaining if told else [], progress if told else remaining or progress,
           "which status means it is in review?")
    settle("done", by_category["done"], [s["name"] for s in statuses], "which status means done?")
    ordered = {s: stages[s] for s in STAGE_NAMES if s in stages}
    return ordered, choices


def check_stages(statuses, stages):
    """Refuse a mapping that could let the CLI move a ticket to done: only `done` may be a done-category status,
    and `done` must be one. Statuses the project no longer lists are still compared by name."""
    category = {s["name"].lower(): s["category"] for s in statuses}
    done = (stages.get("done") or "").lower()
    if "done" in stages and category.get(done, "done") != "done":
        raise ConfigError(f"stage done = {stages['done']!r} must be a status in the done category")
    for stage, status in stages.items():
        if status and stage != "done" and (category.get(status.lower()) == "done" or status.lower() == done):
            raise ConfigError(f"stage {stage} = {status!r} is a status in the done category; "
                              "tickets are never moved to done")


def guess_language(titles):
    """'fr' or 'en' from common words in the titles, None when there is no clear signal."""
    words = [w for t in titles for w in re.findall(r"[a-zàâçéèêëîïôûùüœ]+", t.lower())]
    fr, en = sum(w in FRENCH for w in words), sum(w in ENGLISH for w in words)
    return "fr" if fr > en else "en" if en > fr else None


def my_teams(raw_teams, account_id):
    """The teams the account leads or belongs to, as stored in profile.json."""
    return [{"name": t["nom"], "lead": t["responsable"], "projects": list(t.get("projects") or [])}
            for t in raw_teams if t.get("responsable") == account_id or account_id in (t.get("membres") or [])]


def role_for(project_key, is_manager, account_id, teams):
    if is_manager:
        return "manager"
    if any(t["lead"] == account_id and project_key in t["projects"] for t in teams):
        return "team-lead"
    return "dev"


# ---------- --set ----------

def check_template(kind, template):
    if any(unicodedata.category(c) in HIDDEN_CATEGORIES for c in template) or len(template) > TEMPLATE_MAX:
        raise ConfigError(f"{kind} template: expected visible text of at most {TEMPLATE_MAX} characters")
    unknown = sorted(set(re.findall(r"\{(\w*)\}", template)) - set(PLACEHOLDERS))
    if unknown or re.sub(r"\{\w*\}", "", template).count("{") or "}" in re.sub(r"\{\w*\}", "", template):
        raise ConfigError(f"{kind} template {template!r}: placeholders are {{key}}, {{type}}, {{sprint}}, {{summary}}")
    needed = "{key}" in template if kind == "commit" else "{key}" in template or "{summary}" in template
    if not needed:
        raise ConfigError(f"{kind} template {template!r} must contain {'{key}' if kind == 'commit' else '{key} or {summary}'}")


def _pairs(items, known):
    for item in items or []:
        key, eq, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if not eq or not key or not value:
            raise ConfigError(f"--set {item!r}: expected key=value; keys are {known}")
        yield key, value


def parse_sets(items):
    """The --set of `setup`, which is for the whole machine -> {key: value}. A key that once lived here says where
    it went."""
    known = "language=fr|en|project and detail=full|light"
    sets = {}
    for key, value in _pairs(items, known):
        name = key.split(":", 1)[0]
        if key in ("project", "epic", "prefix"):
            raise ConfigError(f"--set {key}: setup is for the whole machine; the project, the epic and the title prefix "
                              "are chosen in the spec (/adria-bt:spec)")
        if key.startswith("stage."):
            raise ConfigError(f"--set {key}: stages belong to a Jira project; set one with: "
                              f"adria project setup KEY --set {key}=STATUS")
        if name in ("commit", "branch"):
            raise ConfigError(f"--set {key}: templates belong to a repository; store one with: "
                              f"adria repo set --{name} TEMPLATE")
        if key == "language" and value not in ("fr", "en", "project"):
            raise ConfigError("--set language: expected fr, en or project")
        if key == "detail" and value not in ("full", "light"):
            raise ConfigError("--set detail: expected full or light")
        if key not in ("language", "detail"):
            raise ConfigError(f"--set {key}: unknown key; keys are {known}")
        sets[key] = value
    return sets


def parse_project_sets(items):
    """The --set of `project setup` -> {key: value}."""
    known = ("stage.<todo|doing|review|done|blocked> (none for doing or review: never moved there), language=fr|en "
             "and create=never|allowed")
    sets = {}
    for key, value in _pairs(items, known):
        if key == "language":
            if value not in ("en", "fr"):
                raise ConfigError("--set language: expected fr or en")
        elif key == "create":
            if value not in ("never", "allowed"):
                raise ConfigError("--set create: expected never or allowed")
        elif not (key.startswith("stage.") and key[6:] in STAGE_NAMES):
            raise ConfigError(f"--set {key}: unknown key; keys are {known}")
        elif value.lower() == "none" and key[6:] not in MOVABLE_STAGES:
            raise ConfigError(f"--set {key}={value}: only stage.doing and stage.review take none")
        sets[key] = value
    return sets


def stored_templates():
    """repos.json keyed by the remotes as they are normalised today: an entry stored under another host of the same
    repository still counts."""
    stored = config.read_json(config.home() / "repos.json")
    merged = {}
    for remote in sorted(stored, key=lambda r: normalize_remote(r) == r):   # the current form wins
        merged.setdefault(normalize_remote(remote), {}).update(stored[remote])
    return merged


# =====================================================================================================
# Git
# =====================================================================================================

@dataclass
class Repo:
    path: Path
    remote: str            # normalized, None when the repository has no origin
    subjects: list         # newest first, merge commits included
    branches: list


class Git:
    """Reads a folder's repositories: the folder itself, or its immediate sub-folders when it only groups them."""

    def _run(self, cwd, *args):
        try:
            r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout if r.returncode == 0 else None

    def repositories(self, path):
        path = Path(path).resolve()
        if (path / ".git").exists():
            folders = [path]
        else:
            folders = [c for c in sorted(path.iterdir()) if c.is_dir() and (c / ".git").exists()] if path.is_dir() else []
        if not folders and path.is_dir() and (top := self._run(path, "rev-parse", "--show-toplevel")):
            folders = [Path(top.strip())]
        repos = []
        for folder in folders:
            url = self._run(folder, "remote", "get-url", "origin")
            log = self._run(folder, "log", "-n", str(HISTORY_COMMITS), "--format=%s") or ""
            refs = self._run(folder, "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes") or ""
            repos.append(Repo(folder, normalize_remote(url) if url and url.strip() else None,
                              [s for s in log.splitlines() if s.strip()], [b for b in refs.splitlines() if b.strip()]))
        return repos

    def current_branch(self, folder):
        """The checked out branch, None on a detached head."""
        out = self._run(folder, "symbolic-ref", "--short", "-q", "HEAD")
        return out.strip() if out else None

    def has_branch(self, folder, name):
        """Whether the repository has the branch, its own or origin's as last fetched."""
        return any(self._run(folder, "show-ref", "--verify", "-q", f"refs/{where}/{name}") is not None
                   for where in ("heads", "remotes/origin"))

    def default_branch(self, folder):
        """The branch origin/HEAD names, None when this clone does not record it."""
        out = self._run(folder, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
        return out.strip()[len("origin/"):] if out else None

    def origin_branches(self, folder):
        """Origin's branches as last fetched, without `origin/`, the most recently committed first."""
        prefix = "refs/remotes/origin/"
        out = self._run(folder, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", prefix) or ""
        # split on the newline only: a ref name may hold other characters that splitlines() breaks on
        return [ref[len(prefix):] for ref in out.split("\n") if ref and ref != prefix + "HEAD"]

    def distance(self, folder, name):
        """How many commits of HEAD's own line origin's branch does not contain, None when that cannot be counted.
        Only the first parents of HEAD are walked, so what was merged into the branch does not move its base. The
        branch contains all it reaches, through any parent."""
        out = self._run(folder, "rev-list", "--count", "--first-parent", f"refs/remotes/origin/{name}..HEAD", "--")
        return int(out) if out else None

    def recorded_base(self, folder, branch):
        """The base written in this repository's own git config for the branch, None when there is none."""
        out = self._run(folder, "config", "--local", "--get", f"branch.{branch}.adriabase")
        return out.strip() if out else None

    def ahead_behind(self, folder, branch):
        """(commits not on the remote, commits only on the remote) as of the last fetch or push; None when the
        remote has no such branch."""
        out = self._run(folder, "rev-list", "--left-right", "--count",
                        f"refs/remotes/origin/{branch}...refs/heads/{branch}", "--")
        if out is None:
            return None
        behind, ahead = out.split()
        return int(ahead), int(behind)

    def user_email(self):
        out = self._run(".", "config", "user.email")
        return out.strip() if out else None


# =====================================================================================================
# Credentials protection and the token
# =====================================================================================================

def settings_path():
    return Path(os.environ.get("ADRIA_BT_SETTINGS") or Path.home() / ".claude" / "settings.json")


def credentials_rule(path, home):
    """The Claude Code permission rule for a credentials file. `~/` is under the home folder; `//` is an absolute
    path, with Windows paths in POSIX form (`D:\\x\\y` is `//d/x/y`). Both arguments are pure paths."""
    try:
        return f"Read(~/{path.relative_to(home).as_posix()})"
    except ValueError:
        pass
    posix = path.as_posix()
    drive = re.match(r"^([A-Za-z]):/(.*)$", posix)
    return f"Read(//{drive.group(1).lower()}/{drive.group(2)})" if drive else f"Read(/{posix})"


def deny_rules():
    """The rule that keeps the agent away from the credentials file, for where that file really is."""
    return [credentials_rule((config.home() / "credentials.json").absolute(), Path.home())]


def _no_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def _finite(text):
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError(f"{text} overflows")
    return value


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate keys")
    return dict(pairs)


def _read_settings(target):
    """-> (raw text, data), (None, {}) when the file does not exist. ValueError when it cannot be trusted to be
    rewritten without changing its meaning: not JSON, NaN or Infinity, an overflowing number, a duplicate key,
    or a `permissions.deny` that is not a list."""
    if not target.exists():
        return None, {}
    raw = target.read_text(encoding="utf-8-sig")
    data = json.loads(raw, parse_constant=_no_constant, parse_float=_finite, object_pairs_hook=_no_duplicates)
    if not isinstance(data, dict):
        raise ValueError("the top level is not an object")
    permissions = data.get("permissions", {})
    if not isinstance(permissions, dict) or not isinstance(permissions.get("deny", []), list):
        raise ValueError("permissions.deny is not a list")
    return raw, data


def _resolve(path):
    """Where a settings path really lives: a symlink is followed so the link itself is never replaced."""
    return Path(path).resolve()


def credentials_protected(path):
    try:
        deny = _read_settings(_resolve(path))[1].get("permissions", {}).get("deny", [])
    except (ValueError, OSError):
        return False
    return all(rule in deny for rule in deny_rules())


def protect_credentials(path, dry_run=False):
    """Add the deny rules for credentials.json to the Claude settings, once, after a timestamped backup.
    A settings file that is a symlink is rewritten at its target so the link survives.
    -> ('set' | 'kept' | 'invalid', text)."""
    path = Path(path)
    target = _resolve(path)
    try:
        raw, data = _read_settings(target)
    except (ValueError, OSError) as e:
        return "invalid", (f"{path} cannot be used ({e}); left untouched. Add {' and '.join(deny_rules())} "
                           "to permissions.deny by hand")
    deny = data.get("permissions", {}).get("deny", [])
    missing = [rule for rule in deny_rules() if rule not in deny]
    if not missing:
        return "kept", f"{', '.join(deny_rules())} in {path}"
    if not dry_run:
        if raw is not None:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            backup, n = path.with_name(f"{path.name}.bak-{stamp}"), 0
            while backup.exists():
                n += 1
                backup = path.with_name(f"{path.name}.bak-{stamp}-{n}")
            shutil.copy2(target, backup)
        data.setdefault("permissions", {})["deny"] = deny + missing
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, target)
    backup_note = "" if raw is None else (" (a backup would be written next to it)" if dry_run
                                          else " (backup written next to it)")
    return "set", f"{'would add' if dry_run else 'added'} {', '.join(missing)} to {path}{backup_note}"


class Clipboard:
    """The system clipboard through the platform's own command line tool."""

    def _commands(self):
        system = platform.system()
        if system == "Windows":
            ps = ["powershell", "-NoProfile", "-Command"]
            return [ps + ["Get-Clipboard"]], [ps + ["Set-Clipboard -Value $null"]]
        if system == "Darwin":
            return [["pbpaste"]], [["pbcopy"]]
        return ([["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"]],
                [["wl-copy", "--clear"], ["xclip", "-selection", "clipboard"]])

    def _first_that_works(self, candidates, stdin=None):
        for command in candidates:
            try:
                r = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   input=stdin, timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                return r.stdout
        raise OSError("no clipboard tool worked")

    def read(self):
        return self._first_that_works(self._commands()[0])

    def clear(self):
        self._first_that_works(self._commands()[1], stdin="")


def claude_email():
    """The email of the Claude login, None when there is none. The file holds secrets elsewhere:
    nothing but oauthAccount.emailAddress is taken from it."""
    path = Path(os.environ.get("ADRIA_BT_CLAUDE_JSON") or Path.home() / ".claude.json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))["oauthAccount"]["emailAddress"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _stored_email():
    try:
        return config.stored_email("jira")
    except (ConfigError, OSError, AttributeError):   # an unreadable credentials file offers no candidate
        return None


def _plain(label):
    return re.sub(r"[^a-z0-9]", "", label.lower())


def _on_site_domain(email):
    """Whether the email's domain is named like the Jira site: https://demo-co.atlassian.net and x@democo.tld."""
    site = urlparse(config.site()["jira"]["site"]).hostname
    return _plain(email.rpartition("@")[2].split(".")[0]) == _plain(site.split(".")[0])


def email_candidates(git):
    """-> [(email, note)] for the Jira account, the one to recommend first. Local reads only.
    The stored email comes first, because it has already worked."""
    found = [(_stored_email(), "stored with the current token"), (claude_email(), "your Claude account"),
             (git.user_email(), "git user.email")]
    found = [(email, note) for email, note in found if isinstance(email, str) and EMAIL_RE.fullmatch(email)]
    # stable, so Claude stays ahead of git when both or neither match
    found.sort(key=lambda f: (f[1] != "stored with the current token", not _on_site_domain(f[0])))
    candidates, seen = [], set()
    for email, note in found:
        if email.lower() in seen:
            continue
        seen.add(email.lower())
        candidates.append((email, note + (", domain matches the Jira site" if _on_site_domain(email) else "")))
    return candidates


def render_email_choice(candidates):
    lines = ["email: which email do you sign in to Jira with?"]
    for email, note in candidates:
        value = f'"{email}"' if "'" in email else email
        lines.append(f"  --email {value}    ({note})")
    return "\n".join(lines + ['  --email "<EMAIL>"'])


def open_token_page(opener=None):
    (opener or webbrowser.open)(TOKEN_URL)
    return TOKEN_URL


def token_from_clipboard(clipboard):
    """The clipboard's content when it looks like one token. The content is never echoed in a message."""
    try:
        text = clipboard.read().strip()
    except OSError:
        raise ConfigError("could not read the clipboard") from None
    if not text:
        raise ConfigError("the clipboard is empty; copy the token first")
    if re.search(r"\s", text) or not MIN_TOKEN <= len(text) <= MAX_TOKEN:
        raise ConfigError("the clipboard does not hold a single token; copy only the token")
    return text


def check_token(make_jira, email, token, again, later):
    """The display name of the account the token signs in to. ConfigError when that is not confirmed, so that
    nothing unchecked is stored. Only a 401 or 403 blames the token or the email, and ends with `again`; anything
    else is Jira failing to answer properly, and ends with `later`."""
    status = 0
    try:
        return make_jira(email, token).me()["displayName"]
    except ApiError as e:
        status = e.status
        if status in (401, 403):
            hint = f": {TOKEN_HINT}; then {again}" if status == 401 else f"; {again}"
            raise ConfigError(f"Jira refused the token (HTTP {status}){hint}") from None
    except (KeyError, TypeError):   # JSON, but not an account
        pass
    raise ConfigError("Jira could not be reached or answered with an error"
                      + (f" (HTTP {status})" if status else "") + f"; the token was not stored, {later}")


def store_token_from_clipboard(clipboard, email, make_jira, save=None):
    """Check the clipboard's token against Jira, store it, clear the clipboard. -> (display name, cleared).
    Once a token has been read it is cleared from the clipboard whatever happens next."""
    token = token_from_clipboard(clipboard)
    cleared = False
    try:
        name = check_token(make_jira, email, token, "copy it again and retry", "copy it again and retry later")
        (save or config.save_credentials)("jira", email, token)
    finally:
        try:
            clipboard.clear()
            cleared = True
        except OSError:
            pass
    return name, cleared


# =====================================================================================================
# The report
# =====================================================================================================

class Report:
    def __init__(self, dry_run=False, done="setup complete"):
        self.dry_run, self.done, self.set, self.kept, self.warnings = dry_run, done, [], [], []
        self.undecided = []

    def put(self, how, label, value):
        (self.kept if how == "kept" else self.set).append(f"{label} = {visible(str(value))}")

    def render(self):
        out = ["dry run: nothing is written"] if self.dry_run else []
        for title, lines in (("set", self.set), ("kept", self.kept), ("not decided", self.undecided),
                             ("warnings", self.warnings)):
            if lines:
                out += [f"{title}:"] + [f"  {line}" for line in lines]
        return "\n".join(out + [self.done])


def _save(path, data):
    """Replace one configuration file whole: written next to it first, so that a failure leaves the old one."""
    temp = path.with_name(path.name + ".tmp")
    try:
        config.write_json(temp, data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# =====================================================================================================
# The global setup: who the user is, on this machine
# =====================================================================================================

SOFT_ERRORS = (ApiError, MyTimeError, KeyError, TypeError, ValueError)
ROLES = ("dev", "team-lead", "manager")


def roles_text(roles):
    """{project: role} as `dev: A, B; team-lead: C`."""
    found = {role: [k for k in sorted(roles) if roles[k] == role] for role in (*ROLES, *sorted(set(roles.values())))}
    return "; ".join(f"{role}: {', '.join(keys)}" for role, keys in found.items() if keys)


def _profile(jira, mytime, old, sets, report):
    """profile.json as it should be now. Everything Jira and MyTime know is read again; `language` and `detail` are the
    user's and are kept unless --set. A soft read that fails keeps the stored value."""
    me = jira.me()
    if old.get("accountId") not in (None, me["accountId"]):
        report.warnings.append("profile.json belonged to another Jira account; it was rebuilt")
        old = {}
    profile = dict(old)

    def put(key, label, value, show=str):
        report.put("kept" if key in old and old[key] == value else "set", label, show(value))
        profile[key] = value

    def soft(key, label, compute, failed, show):
        try:
            value = compute()
        except SOFT_ERRORS as e:
            stored = "the stored value is kept" if key in old else "not set"
            report.warnings.append(f"{failed} ({type(e).__name__}): {stored}; run setup again later")
            if key in old:
                report.put("kept", label, show(old[key]))
            return
        put(key, label, value, show)

    def show_teams(teams):
        return ", ".join(t["name"] + (" (lead)" if t["lead"] == me["accountId"] else "") for t in teams) or "none"

    put("accountId", "profile.account", me["accountId"])
    put("displayName", "profile.name", me["displayName"])
    put("ticketDetail", "profile.detail", sets.get("detail") or old.get("ticketDetail") or "full")
    language = sets.get("language") or old.get("language") or "project"   # project: each project's own
    if language == "project":
        profile.pop("language", None)
    else:
        profile["language"] = language
    unchanged = bool(old) and old.get("language") == profile.get("language")
    report.put("kept" if unchanged else "set", "profile.language", language)
    soft("manager", "profile.manager", lambda: mytime.managers_group in jira.groups_of(me["accountId"]),
         "could not read the account's groups", lambda v: "yes" if v else "no")
    soft("teams", "profile.teams", lambda: my_teams(mytime.teams(), me["accountId"]),
         "MyTime could not be read", show_teams)
    put("projects", "profile.projects", jira.projects(),
        lambda found: ", ".join(f"{p['key']} ({printable(p['name'])})" for p in found) or "none")
    if "manager" in profile and "teams" in profile:
        keys = {p["key"] for p in profile["projects"]} | {k for t in profile["teams"] for k in t["projects"]}
        put("roles", "profile.roles", {k: role_for(k, profile["manager"], me["accountId"], profile["teams"])
                                       for k in sorted(keys)}, roles_text)
    return profile


def run(set_args, connect, dry_run=False, settings=None):
    """Configure the machine. -> the Report. Raises ConfigError / ApiError on a real failure, before anything on disk
    changes: the credentials rule is added and profile.json is written last."""
    sets = parse_sets(set_args)
    report = Report(dry_run)
    jira, mytime = connect(dry_run)   # ConfigError when there is no token yet
    path = config.home() / "profile.json"
    old = config.read_json(path)
    profile = _profile(jira, mytime, old, sets, report)
    how, text = protect_credentials(settings or settings_path(), dry_run)
    if not dry_run and profile != old:
        _save(path, profile)
    if how == "invalid":
        report.warnings.append(text)
    else:
        (report.kept if how == "kept" else report.set).insert(0, f"credentials protection = {text}")
    return report


# =====================================================================================================
# A Jira project: detected at its first use, then read from its file
# =====================================================================================================

def _detect(jira, key, old, sets, fresh, report):
    """The project's configuration: what `old` holds, `sets` over it, and what is missing detected from Jira.
    A stage that cannot be told is left out. `fresh` detects everything again, except the stages the user said tickets
    are never moved to; `old` is still what the report compares with. ConfigError, with nothing to store, when a stage
    would let a ticket move to done."""
    cfg = copy.deepcopy(old)
    cfg["key"] = key
    if fresh:
        stored = old.get("stages") or {}
        never = {s: None for s in MOVABLE_STAGES if s in stored and stored[s] is None}
        for detected in ("language", "stages", "ticketTypes", "sprintField"):
            cfg.pop(detected, None)
        if never:
            cfg["stages"] = never

    def put(how, label, value):
        report.put(how, f"project {key}.{label}", value)

    if cfg.get("ticketTypes"):
        put("kept", "ticketTypes", ", ".join(cfg["ticketTypes"]))
    else:
        try:
            levels = jira.issue_type_levels(key)
        except ApiError as e:
            if e.status in (403, 404):
                raise _no_project(key) from None
            raise
        cfg["ticketTypes"] = [n for n, level in levels.items() if level == 0]
        put("kept" if old.get("ticketTypes") == cfg["ticketTypes"] else "set", "ticketTypes",
            ", ".join(cfg["ticketTypes"]))

    have = dict(old.get("stages") or {})
    known = dict(cfg.get("stages") or {})
    forced_raw = {k[6:]: v for k, v in sets.items() if k.startswith("stage.")}
    if forced_raw or any(s not in known for s in config.STAGES):
        statuses = jira.project_statuses(key)
        forced = {s: None if v.lower() == "none" else canonical_status(statuses, v) for s, v in forced_raw.items()}
        cfg["stages"], choices = infer_stages(statuses, {**known, **forced})
        check_stages(statuses, cfg["stages"])
        for choice in choices:
            could = " or ".join(printable(value) for value, _ in choice.candidates)
            report.undecided.append(f"project {key}.stages.{choice.key[6:]}" + (f" (could be: {could})" if could else ""))
    for stage, status in cfg["stages"].items():
        put("kept" if stage in have and have[stage] == status else "set", f"stages.{stage}",
            "never moved there" if status is None else status)
    for stage in STAGE_NAMES:
        if stage in have and stage not in cfg["stages"]:
            put("set", f"stages.{stage}", "not set")

    if cfg.get("sprintField"):
        put("kept", "sprintField", cfg["sprintField"])
    else:
        field_id = jira.sprint_field_id()
        if field_id and jira.uses_sprints(key, field_id):
            cfg["sprintField"] = field_id
            put("kept" if old.get("sprintField") == field_id else "set", "sprintField", field_id)
        else:
            unchanged = fresh and old and not old.get("sprintField")
            put("kept" if unchanged else "set", "sprints", "not used: no open or recent sprint")

    if "language" in sets:
        cfg["language"] = sets["language"]
        put("kept" if old.get("language") == cfg["language"] else "set", "language", cfg["language"])
    elif cfg.get("language"):
        put("kept", "language", cfg["language"])
    else:
        try:
            guess = guess_language(jira.recent_summaries(key, mine=True)) \
                or guess_language(jira.recent_summaries(key, mine=False))
        except ApiError as e:
            guess = old.get("language")   # a failed read detects nothing, so it removes nothing
            report.warnings.append(f"could not read recent tickets to guess the language ({e.status})")
        if guess:
            cfg["language"] = guess
            put("kept" if old.get("language") == guess else "set", "language", guess)
        elif old.get("language"):
            put("set", "language", "not set: the recent ticket titles give no clear signal")

    if "create" in sets:
        cfg["create"] = sets["create"]
        put("kept" if old.get("create") == cfg["create"] else "set", "create", cfg["create"])
    elif "create" in cfg:
        put("kept", "create", cfg["create"])

    order = ("key", "language", "stages", "ticketTypes", "sprintField", "create")
    cfg = {k: cfg[k] for k in order if k in cfg} | {k: v for k, v in cfg.items() if k not in order}
    return config.validate_project(cfg, f"project {key}")


def load_project(connect, key, sprints=False):
    """A project's configuration for a command that needs it: the stored one, else detected and stored now, which is
    said on stderr. Storing it is a local write, so a --dry-run does it too. `connect` builds the Jira client and is
    called only when there is something to detect.

    `sprints` is for a command whose result depends on them. A project first used between two sprints is stored
    without any, so that answer is asked again rather than kept: tickets would silently stay out of every sprint."""
    cfg = config.project(key)
    if cfg and sprints and not cfg.get("sprintField"):
        jira = connect()
        field_id = jira.sprint_field_id()
        if field_id and jira.uses_sprints(key, field_id):
            cfg = {**config.read_json(config.project_path(key)), "sprintField": field_id}
            _save(config.project_path(key), cfg)
            print(f"project {key} now uses sprints: stored in {config.project_path(key)}", file=sys.stderr)
    if cfg:
        return cfg
    report, path = Report(), config.project_path(key)
    cfg = _detect(connect(), key, {}, {}, False, report)
    _save(path, cfg)
    print(f"project {key}: settings read from Jira and kept in {path}, nothing to do", file=sys.stderr)
    for warning in report.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return cfg


def setup_project(connect, key, set_args, fresh=False, dry_run=False):
    """`project setup`: detect, change, or with `fresh` detect again. -> the Report."""
    sets = parse_project_sets(set_args)
    path = config.project_path(key)
    report = Report(dry_run, done=f"project {key}: configured")
    old = config.read_json(path)     # not validated: this is also how a file that lacks something is completed
    if old.get("key", key) != key:   # its stages are another project's, and one of them could be a done status here
        raise ConfigError(f"{path} is the configuration of project {old['key']}, not {key}: rename or remove it")
    cfg = _detect(connect(), key, old, sets, fresh, report)
    if not dry_run and cfg != old:
        _save(path, cfg)
    return report


def create_mark(key):
    """The "create" the user stored for a project, None without one. The file is not validated: the mark counts
    whatever else it lacks."""
    return config.read_json(config.project_path(key)).get("create") if PROJECT_KEY_RE.fullmatch(key) else None


def creatable(jira):
    """The keys of the projects where a ticket can be created, from one search and the marks on this machine."""
    return {key for key, kind in jira.creatable_projects().items()
            if not creation_refusal(key, create_mark(key), True, kind)}


def project_list(jira):
    """[{key, name, mine, create}] of the reachable projects, those holding the user's recent tickets first."""
    mine = Counter(t["fields"]["project"]["key"] for t in jira.my_tickets(["project"]))
    projects, allowed = jira.projects(), creatable(jira)
    return sorted(({**p, "mine": mine[p["key"]], "create": p["key"] in allowed} for p in projects),
                  key=lambda p: (-p["mine"], p["key"]))


# =====================================================================================================
# Epics: which one the user may mean
# =====================================================================================================

def history_keys(repos, projects):
    """Ticket keys of these projects in the repositories' recent commits, newest first, KEYS_PER_REPO of each."""
    keys = []
    for repo in repos:
        seen = dict.fromkeys(m.group(0) for subject in repo.subjects for m in ANY_KEY_RE.finditer(subject)
                             if m.group(1) in projects)
        keys += [k for k in list(seen)[:KEYS_PER_REPO] if k not in keys]
    return keys


def _no_project(key):
    return ConfigError(f"project {key}: no such project, or you cannot see it")


def epic_list(jira, repos, project=None):
    """[{key, summary, project, mine, here, prefixes: [{text, tickets}]}], best first: the epics of the user's recent
    tickets and of those the folder's history names, without the finished ones and those of projects where no ticket
    can be created. With `project`, only that project's, then its other open epics; Refused when nothing can be
    created there. Reads only."""
    reachable = jira.project_keys()
    if project and project not in reachable:
        raise _no_project(project)
    if project and (reason := jira.no_creation_reason(project, create_mark(project))):
        raise Refused(reason)
    allowed = {project} if project else creatable(jira)
    mine = [normalize_ticket(t) for t in jira.my_tickets(TICKET_FIELDS, project)]
    here = [normalize_ticket(t) for t in jira.tickets(history_keys(repos, {project} if project else reachable))]
    under = {t.key: t for t in mine + here if t.epic}
    of_mine, of_here = Counter(t.epic for t in mine if t.epic), Counter(t.epic for t in here if t.epic)

    def row(key, summary, found_in, prefixes=()):
        return {"key": key, "summary": printable(summary), "project": found_in, "mine": of_mine[key],
                "here": of_here[key], "prefixes": [{"text": p, "tickets": n} for p, n in prefixes]}

    rows = []
    for epic in jira.tickets(sorted({*of_mine, *of_here}), ["summary", "project", "status"]):
        f = epic["fields"]
        if (f["status"].get("statusCategory") or {}).get("key") == DONE_CATEGORY:
            continue
        if f["project"]["key"] not in allowed:
            continue
        prefixes = rank(p for t in under.values() if t.epic == epic["key"] and (p := title_prefix(t.summary)))
        rows.append(row(epic["key"], f["summary"], f["project"]["key"], prefixes))
    rows.sort(key=lambda r: (-r["here"], -r["mine"], r["key"]))
    if project:
        listed = {r["key"] for r in rows}
        rows += [row(key, summary, project) for key, summary in jira.open_epics(project, RECENT_TICKETS)
                 if key not in listed]
    return rows[:RECENT_TICKETS]


# =====================================================================================================
# Repositories: templates stored, else read from the history
# =====================================================================================================

def _short(remote):
    return remote.rsplit("/", 1)[-1]


def short_names(remotes):
    """{remote: the name it is shown and chosen by}: its last part, the whole remote when two share that."""
    lasts = [_short(r) for r in remotes]
    return {r: (_short(r) if lasts.count(_short(r)) == 1 else r) for r in remotes}


def reachable_projects(profile=None):
    """[{key, name}] of the projects the profile lists. A profile written before it listed them gives the keys of its
    roles and of the project files, without a name. Local files only."""
    if profile is None:
        profile = config.read_json(config.home() / "profile.json")
    if "projects" in profile:
        return profile["projects"]
    keys = set(profile.get("roles") or {}) | set(config.stored_project_keys())
    return [{"key": k, "name": None} for k in sorted(keys)]


def templates(repo, stored, key_re):
    """{commit, branch} of a repository: what repos.json holds, else what its history shows, else None. Nothing is
    stored here; `key_re` matches the keys of the reachable projects."""
    entry = stored.get(repo.remote, {})
    return {"commit": entry.get("commit") or repo_commit_template(repo.subjects, key_re),
            "branch": entry.get("branch") or repo_branch_template(repo.subjects, repo.branches, key_re)}


def set_templates(repos, name, commit=None, branch=None, dry_run=False):
    """`repo set`: store the templates of one repository of the folder, `name` choosing it among several.
    -> the Report."""
    wanted = {kind: value for kind, value in (("commit", commit), ("branch", branch)) if value is not None}
    if not wanted:
        raise ConfigError("nothing to store: pass --commit TEMPLATE, --branch TEMPLATE or both")
    for kind, template in wanted.items():
        check_template(kind, template)
    names = short_names([r.remote for r in repos if r.remote])
    if not names:
        raise ConfigError("no git repository with an origin remote here or in its sub-folders")
    known = ", ".join(names.values())
    if name is None and len(names) > 1:
        raise ConfigError(f"this folder holds several repositories: pass --repo with one of {known}")
    remote = next((r for r, short in names.items() if name in (None, r, short)), None)
    if remote is None:
        raise ConfigError(f"no repository {name!r} here; they are {known}")
    path = config.home() / "repos.json"
    old, stored = config.read_json(path), stored_templates()
    entry = stored.setdefault(remote, {})
    report = Report(dry_run, done=f"repository {names[remote]}: stored")
    for kind, template in wanted.items():
        report.put("kept" if entry.get(kind) == template else "set", f"repos.{names[remote]}.{kind}", template)
        entry[kind] = template
    if not dry_run and stored != old:
        _save(path, stored)
    return report


# =====================================================================================================
# Local state: who the user is and what the folder holds, from local files and local git only
# =====================================================================================================

@dataclass
class Local:
    email: str            # the stored Jira email, None when there is no Jira entry (the token itself is never read)
    profile: dict
    projects: list        # reachable_projects
    repos: list           # {name, remote, path, commit, branch} of each repository that has an origin remote
    stored: dict          # repos.json
    missing: list         # what stops adria being usable: the pieces both status and context report


def local_state(path, git):
    """Read every local file once. Reads nothing from the network and never the token. A missing repository, project
    or template is nothing missing. An unreadable or invalid file raises ConfigError."""
    missing = []
    email = config.stored_email("jira")
    if not email:
        missing.append("jira credentials")
    profile = config.read_json(config.home() / "profile.json")
    if not profile.get("accountId"):
        missing.append("profile")
    projects = reachable_projects(profile)
    key_re = key_pattern([p["key"] for p in projects])
    stored = stored_templates()
    found = [r for r in git.repositories(path) if r.remote]
    names = short_names([r.remote for r in found])
    repos = [{"name": names[r.remote], "remote": r.remote, "path": str(r.path), **templates(r, stored, key_re)}
             for r in found]
    return Local(email, profile, projects, repos, stored, missing)


def _language(language):
    return f"language {language}" if language else "language of each project"


def status(path, git, settings=None):
    """-> text. Reads nothing from the network and never the token."""
    state = local_state(path, git)
    lines, missing, profile = [], list(state.missing), state.profile

    if state.email:
        lines.append(f"jira credentials: stored for {state.email}")
    else:
        lines.append("jira credentials: missing (run: adria auth open jira, then "
                     "adria auth set jira --from-clipboard --email <your Jira email>; "
                     "adria auth email lists candidates)")
    if credentials_protected(settings or settings_path()):
        lines.append("credentials protection: on")
    else:
        lines.append("credentials protection: missing (run: adria setup)")
        missing.append("credentials protection")

    if profile.get("accountId"):
        lines.append(f"profile: {profile.get('displayName', '-')}, detail {profile.get('ticketDetail', 'full')}, "
                     + _language(profile.get("language")))
        lines.append(f"roles: {roles_text(profile.get('roles') or {}) or 'not set'}")
    else:
        lines.append("profile: missing (run: adria setup)")
    lines.append(f"projects: {', '.join(p['key'] for p in state.projects) or 'none known'}")

    if not state.repos:
        lines.append(f"folder: no git repository with an origin remote in {path}")
    for repo in state.repos:
        for kind in ("commit", "branch"):
            if repo[kind]:
                where = "stored" if state.stored.get(repo["remote"], {}).get(kind) else "from the history"
                lines.append(f"  {repo['name']} {kind}: {printable(repo[kind])} ({where})")
            else:
                lines.append(f"  {repo['name']} {kind}: no {kind} template (run: adria repo set --repo {repo['name']} "
                             f"--{kind} TEMPLATE)")
    lines.append("status: ready" if not missing else
                 f"status: not ready, missing {', '.join(missing)}; run adria setup")
    return "\n".join(lines)


# =====================================================================================================
# Context: the same local state as one answer for the skills and hooks
# =====================================================================================================

def context(path, git):
    """-> dict, every key present, None where unknown. `ready` is the local state having nothing missing."""
    state = local_state(path, git)
    profile = state.profile
    return {
        "site": config.site()["jira"]["site"],
        "ready": not state.missing,
        "missing": state.missing,
        "user": {"name": profile.get("displayName") if profile.get("accountId") else None,
                 "roles": profile.get("roles") or {}},
        "projects": state.projects,
        "ticket": {"language": profile.get("language"), "detail": profile.get("ticketDetail") or "full"},
        "repos": state.repos,
    }


def render_context(ctx):
    """The context as a few short lines, ending with `ready` or `not ready: <missing>`."""
    user, ticket = ctx["user"], ctx["ticket"]
    lines = [f"site: {ctx['site']}",
             f"user: {user['name'] or 'unknown'}, roles {roles_text(user['roles']) or 'not set'}",
             f"projects: {', '.join(p['key'] for p in ctx['projects']) or 'none known'}",
             f"tickets: {_language(ticket['language'])}, detail {ticket['detail']}"]
    for repo in ctx["repos"]:
        lines.append(f"repo {repo['name']}: commit {printable(repo['commit']) or 'unknown'}, "
                     f"branch {printable(repo['branch']) or 'unknown'}")
    lines.append("ready" if ctx["ready"] else f"not ready: {', '.join(ctx['missing'])}")
    return "\n".join(lines)
