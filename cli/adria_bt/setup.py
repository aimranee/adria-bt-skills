"""adria setup: work the whole configuration out from Jira, MyTime and git, and ask only what cannot be inferred.

The first half is pure functions (no network, no files) so each rule can be tested alone.
The second half reads the services, merges with what is already configured, and writes
profile.json, projects/<KEY>.json and repos.json under config.home(), plus one deny rule in the
user's Claude settings that keeps the credentials file away from the agent.

Existing configuration is kept; only what is missing is filled, `--set` overrides, and `--fresh` detects the
folder's configuration again.
"""
import copy
import json
import os
import platform
import re
import shutil
import subprocess
import time
import webbrowser
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import config
from .config import ConfigError, normalize_remote
from .http import ApiError
from .jira import printable
from .mytime import MyTimeError

TOKEN_URL = "https://id.atlassian.com/manage-profile/security/api-tokens"
# the two likely causes of a 401: the token page also makes scoped tokens, which the site's own address refuses
TOKEN_HINT = ('check that the email is the one you sign in to Jira with and that the token was made with '
              '"Create API token", not "with scopes"')
CHANGE_WORDS = ("feature", "feat", "fix", "bugfix", "hotfix", "refactor", "chore", "docs", "test")
IGNORED_BRANCHES = ("main", "master", "develop", "HEAD", "origin")
PLACEHOLDERS = ("key", "type", "sprint", "summary")
STAGE_NAMES = config.STAGES + ("blocked",)
PREFIX_MAX = 40
MIN_TOKEN, MAX_TOKEN = 20, 500   # an API token is one line of this length; anything else is not one
EMAIL_RE = re.compile(r"[\w.%+'-]+@[\w-]+(?:\.[\w-]+)*")   # printed into a command line, so nothing a shell reads
HISTORY_COMMITS = 300
KEYS_PER_REPO = 10   # the newest distinct tickets of each repository: its current epic and prefix, not its oldest
VOTE_WINDOW = 40   # only the newest commits vote: a repository's current convention, not its oldest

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
    """The most frequent template; a tie goes to the first seen. None when there are none."""
    counts = Counter(templates)
    return counts.most_common(1)[0][0] if counts else None


def repo_commit_template(subjects, key_re):
    return vote(t for s in subjects[:VOTE_WINDOW] if not is_merge(s) and (t := commit_template(s, key_re)))


def repo_branch_template(subjects, branches, key_re):
    names = list(branches) + merged_branches(subjects[:VOTE_WINDOW])
    return vote(t for n in names if (t := branch_template(n, key_re)))


def rank(values):
    """[(value, count)], most common first, ties in order of first appearance."""
    return Counter(values).most_common()


def clear_winner(ranked, total, minimum=1):
    """The top value when it covers more than half of the `total` tickets and at least `minimum`, else None."""
    return ranked[0][0] if ranked and ranked[0][1] * 2 > total and ranked[0][1] >= minimum else None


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
    free: str = ""                            # shown as the value when any text is acceptable


def canonical_status(statuses, name):
    """The project's own spelling of a status; ConfigError when it does not exist."""
    for s in statuses:
        if s["name"].lower() == name.strip().lower():
            return s["name"]
    raise ConfigError(f"status {name!r} does not exist in the project; it has: "
                      + ", ".join(s["name"] for s in statuses))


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
    taken = {stages.get("doing"), stages.get("blocked")}
    settle("review", [s for s in progress if s not in taken], progress, "which status means it is in review?")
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
        if stage != "done" and (category.get(status.lower()) == "done" or status.lower() == done):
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
    unknown = sorted(set(re.findall(r"\{(\w*)\}", template)) - set(PLACEHOLDERS))
    if unknown or re.sub(r"\{\w*\}", "", template).count("{") or "}" in re.sub(r"\{\w*\}", "", template):
        raise ConfigError(f"{kind} template {template!r}: placeholders are {{key}}, {{type}}, {{sprint}}, {{summary}}")
    needed = "{key}" in template if kind == "commit" else "{key}" in template or "{summary}" in template
    if not needed:
        raise ConfigError(f"{kind} template {template!r} must contain {'{key}' if kind == 'commit' else '{key} or {summary}'}")


def parse_sets(items):
    """['key=value', ...] -> {key: value}, refusing unknown keys and values that cannot be right."""
    known = "project, epic, prefix, stage.<todo|doing|review|done|blocked>, commit[:repo], branch[:repo], language, detail"
    sets = {}
    for item in items or []:
        key, eq, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if not eq or not key or not value:
            raise ConfigError(f"--set {item!r}: expected key=value; keys are {known}")
        name = key.split(":", 1)[0]
        ok = (key in ("project", "epic", "prefix", "language", "detail")
              or (name in ("commit", "branch")) or (key.startswith("stage.") and key[6:] in STAGE_NAMES))
        if not ok:
            raise ConfigError(f"--set {key}: unknown key; keys are {known}")
        if key == "language" and value not in ("en", "fr"):
            raise ConfigError("--set language: expected en or fr")
        if key == "detail" and value not in ("full", "light"):
            raise ConfigError("--set detail: expected full or light")
        if name in ("commit", "branch"):
            check_template(name, value)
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
    def __init__(self, dry_run=False):
        self.dry_run, self.set, self.kept, self.choices, self.warnings = dry_run, [], [], [], []

    def put(self, how, label, value):
        (self.kept if how == "kept" else self.set).append(f"{label} = {value}")

    @staticmethod
    def _command(key, value):
        item = f"{key}={value}"
        return f'--set "{item}"' if re.search(r"[\s{}<>$&|;]", item) else f"--set {item}"

    def render(self):
        out = ["dry run: nothing is written"] if self.dry_run else []
        for title, lines in (("set", self.set), ("kept", self.kept), ("warnings", self.warnings)):
            if lines:
                out += [f"{title}:"] + [f"  {line}" for line in lines]
        if self.choices:
            out.append("needs a choice:")
            for c in self.choices:
                out.append(f"  {c.key}: {c.what}")
                for value, note in c.candidates:
                    out.append(f"    {self._command(c.key, value)}" + (f"    ({note})" if note else ""))
                if c.free or not c.candidates:
                    out.append(f"    {self._command(c.key, c.free or '<value>')}")
        out.append("setup complete" if not self.choices else f"setup incomplete: {len(self.choices)} choice(s) left")
        return "\n".join(out)


# =====================================================================================================
# The orchestration
# =====================================================================================================

def _short(remote):
    return remote.rsplit("/", 1)[-1]


def short_names(remotes):
    """{remote: the name it is shown and `--set` by}: its last part, the whole remote when two share that."""
    lasts = [_short(r) for r in remotes]
    return {r: (_short(r) if lasts.count(_short(r)) == 1 else r) for r in remotes}


SOFT_ERRORS = (ApiError, MyTimeError, KeyError, TypeError, ValueError)


@dataclass
class Module:
    """What is known about the folder's module once the sets, the existing config and the history are merged."""
    existing_cfg: dict
    existing_name: str
    epic: str
    prefix: str
    left: tuple = None     # (project config, module name) the folder was in before it changed project


class Setup:
    def __init__(self, jira, mytime, repos, sets, report, dry_run, fresh=False):
        self.jira, self.mytime, self.repos, self.sets = jira, mytime, repos, sets
        self.report, self.dry_run = report, dry_run
        self.fresh = fresh        # infer as if nothing were stored for this folder; the report still compares with it
        self.home = config.home()
        self.writes = {}          # path -> new content
        self._real = self._tickets = self._keys = None

    # ---------- shared reads, fetched once and only when needed ----------

    def real_projects(self):
        if self._real is None:
            self._real = self.jira.project_keys()
        return self._real

    def history_keys(self):
        """Ticket keys of real projects in the repositories' recent commits, newest first."""
        if self._keys is None:
            keys = []
            for repo in self.repos:
                seen = []
                for subject in repo.subjects:
                    for m in ANY_KEY_RE.finditer(subject):
                        if m.group(1) in self.real_projects() and m.group(0) not in seen:
                            seen.append(m.group(0))
                keys += [k for k in seen[:KEYS_PER_REPO] if k not in keys]
            self._keys = keys
        return self._keys

    def tickets(self):
        if self._tickets is None:
            found = {t.key: t for t in map(normalize_ticket, self.jira.tickets(self.history_keys()))}
            self._tickets = list(found.values())
        return self._tickets

    def save(self, path, data):
        if data != config.read_json(path):
            self.writes[path] = data

    # ---------- profile ----------

    def profile(self, me):
        path = self.home / "profile.json"
        old = config.read_json(path)
        if old.get("accountId") not in (None, me["accountId"]):
            self.report.warnings.append("profile.json belonged to another Jira account; it was rebuilt")
            old = {}
        profile = dict(old)

        def fill(key, label, compute, forced=False, show=str, soft=None):
            """Keep what is stored, else compute it. `forced` stores the computed value over the old one."""
            if key in old and not forced:
                self.report.put("kept", label, show(old[key]))
                return
            try:
                value = compute()
            except SOFT_ERRORS as e:
                if soft is None:
                    raise
                self.report.warnings.append(f"{soft} ({type(e).__name__}); run setup again later")
                return
            profile[key] = value
            self.report.put("kept" if old.get(key) == value else "set", label, show(value))

        fill("accountId", "profile.account", lambda: me["accountId"])
        fill("displayName", "profile.name", lambda: me["displayName"])
        fill("ticketDetail", "profile.detail", lambda: self.sets.get("detail", "full"), forced="detail" in self.sets)
        if "language" in self.sets:
            fill("language", "profile.language", lambda: self.sets["language"], forced=True)
        fill("manager", "profile.manager",
             lambda: self.mytime.managers_group in self.jira.groups_of(me["accountId"]),
             show=lambda v: "yes" if v else "no", soft="could not read the account's groups, manager not set")

        def show_teams(teams):
            return ", ".join(t["name"] + (" (lead)" if t["lead"] == me["accountId"] else "") for t in teams) or "none"

        fill("teams", "profile.teams", lambda: my_teams(self.mytime.teams(), me["accountId"]), show=show_teams,
             soft="MyTime could not be read, teams and roles not set")
        self.profile_data, self.profile_path, self.me = profile, path, me

    def roles(self, project_key):
        profile = self.profile_data
        if "teams" not in profile or "manager" not in profile:
            return
        roles = dict(profile.get("roles") or {})
        wanted = {p for t in profile["teams"] for p in t["projects"]} | ({project_key} if project_key else set())
        for key in sorted(wanted):
            if key in roles:
                self.report.put("kept", f"profile.roles.{key}", roles[key])
            else:
                roles[key] = role_for(key, profile["manager"], self.me["accountId"], profile["teams"])
                self.report.put("set", f"profile.roles.{key}", roles[key])
        profile["roles"] = roles

    # ---------- project and module ----------

    def project_and_module(self):
        """-> (project key or None, Module). Whatever cannot be settled is added to the report as a choice."""
        try:
            found = [r.remote for r in self.repos if r.remote]
            existing_cfg, existing_name = config.resolve(found, config.projects())
        except ConfigError:
            existing_cfg = existing_name = None
        # what is stored and may be inferred from: nothing on a fresh run, or when --set changes the project
        moving = bool(existing_cfg) and self.sets.get("project") not in (None, existing_cfg["key"])
        usable = bool(existing_cfg) and not moving and not self.fresh
        old = existing_cfg["modules"][existing_name] if usable else {}

        project = self.sets.get("project") or (existing_cfg["key"] if usable else None)
        epic = self.sets.get("epic") or old.get("epic")
        prefix = self.sets.get("prefix") or old.get("titlePrefix")
        if "project" in self.sets and project not in self.real_projects():
            raise ConfigError(f"--set project={project}: no such project, or you cannot see it")

        if project is None:
            ranked = rank(t.project for t in self.tickets())
            project = clear_winner(ranked, len(self.tickets()))
            if project is None:
                self.report.choices += self._project_choices(ranked, len(self.tickets()))
                return None, Module(None, None, epic, prefix)

        left = None
        if existing_cfg and project != existing_cfg["key"]:
            left, existing_cfg, existing_name = (existing_cfg, existing_name), None, None

        choices = []
        pool = [t for t in self.tickets() if t.project == project] if None in (epic, prefix) else []
        if epic is None:
            # tickets without an epic say nothing about which epic is the module's: only the others are counted
            under_epic = [t for t in pool if t.epic]
            ranked = rank(t.epic for t in under_epic)
            epic = clear_winner(ranked, len(under_epic), minimum=2)
            if epic is None:
                names = {t.epic: t.epic_summary for t in under_epic}
                candidates = [(e, f"{printable(names[e])}, {n} of {len(under_epic)} tickets under an epic")
                              for e, n in ranked] or [(e, printable(s)) for e, s in self.jira.open_epics(project)]
                choices.append(Choice("epic", "which epic holds this module's tickets?", candidates, "<EPIC-KEY>"))
        elif "epic" in self.sets:
            self._check_epic(epic, project)

        if prefix is None:
            narrowed = [t for t in pool if t.epic == epic] if epic else pool
            ranked = rank(p for t in narrowed if (p := title_prefix(t.summary)))
            if narrowed or not epic:  # a brand new epic has no tickets to learn from: never borrow another module's
                prefix = clear_winner(ranked, len(narrowed))
            if prefix is None:
                hints = [(p, f"{n} of {len(narrowed)} tickets") for p, n in ranked]
                choices.append(Choice("prefix", "what text starts this module's ticket titles (the part before "
                                                "the colon)?", hints, "<PREFIX>"))
        self.report.choices += choices
        return project, Module(existing_cfg, existing_name, epic, prefix, left)

    def _project_choices(self, ranked, total):
        if ranked:
            return [Choice("project", "which Jira project is this folder for?",
                           [(p, f"{n} of {total} tickets in recent commits") for p, n in ranked])]
        teams = sorted({p for t in self.profile_data.get("teams", []) for p in t["projects"]} & self.real_projects())
        return [Choice("project", "no ticket keys in the recent commits; which Jira project is this folder for?",
                       [(p, "a project of one of your teams") for p in teams], "<KEY>"),
                Choice("epic", "which epic holds this module's tickets?", [], "<EPIC-KEY>"),
                Choice("prefix", "what text starts this module's ticket titles (the part before the colon)?",
                       [], "<PREFIX>")]

    def _check_epic(self, key, project):
        try:
            f = self.jira.issue(key, "issuetype,project")["fields"]
        except ApiError as e:
            if e.status in (400, 404):
                raise ConfigError(f"--set epic={key}: no such ticket") from None
            raise
        if f["issuetype"].get("hierarchyLevel") != 1:
            raise ConfigError(f"--set epic={key}: this ticket is not an epic")
        if f["project"]["key"] != project:
            raise ConfigError(f"--set epic={key}: this epic is in {f['project']['key']}, not {project}")

    def project_config(self, project, module):
        path = self.home / "projects" / f"{project}.json"
        old = config.read_json(path)
        cfg = copy.deepcopy(old) if old else {"key": project}
        if self.fresh:      # what setup detects is detected again; `old` is still what the report compares with
            for detected in ("language", "stages", "ticketTypes", "sprintField"):
                cfg.pop(detected, None)
        lines = []        # held back until the file is known to be valid, so the report never claims a save that did not happen

        def put(how, label, value):
            lines.append((how, f"project {project}.{label}", value))

        if cfg.get("ticketTypes"):
            put("kept", "ticketTypes", ", ".join(cfg["ticketTypes"]))
        else:
            cfg["ticketTypes"] = [n for n, level in self.jira.issue_type_levels(project).items() if level == 0]
            put("kept" if old.get("ticketTypes") == cfg["ticketTypes"] else "set", "ticketTypes",
                ", ".join(cfg["ticketTypes"]))

        have = dict(old.get("stages") or {})
        known = dict(cfg.get("stages") or {})
        forced_raw = {k[6:]: v for k, v in self.sets.items() if k.startswith("stage.")}
        choices = []
        if forced_raw or any(s not in known for s in config.STAGES):
            statuses = self.jira.project_statuses(project)
            forced = {s: canonical_status(statuses, v) for s, v in forced_raw.items()}
            cfg["stages"], choices = infer_stages(statuses, {**known, **forced})
            check_stages(statuses, cfg["stages"])
        for stage, status in (cfg.get("stages") or {}).items():
            put("kept" if have.get(stage) == status else "set", f"stages.{stage}", status)
        for stage in STAGE_NAMES:
            if stage in have and stage not in (cfg.get("stages") or {}):
                put("set", f"stages.{stage}", "not set")

        if cfg.get("sprintField"):
            put("kept", "sprintField", cfg["sprintField"])
        else:
            field_id = self.jira.sprint_field_id()
            if field_id and self.jira.uses_sprints(project, field_id):
                cfg["sprintField"] = field_id
                put("kept" if old.get("sprintField") == field_id else "set", "sprintField", field_id)
            else:
                unchanged = self.fresh and old and not old.get("sprintField")
                put("kept" if unchanged else "set", "sprints", "not used: no open sprint now")

        if cfg.get("language"):
            put("kept", "language", cfg["language"])
        else:
            try:
                guess = guess_language(self.jira.recent_summaries(project, mine=True)) \
                    or guess_language(self.jira.recent_summaries(project, mine=False))
            except ApiError as e:
                guess = old.get("language")   # a failed read detects nothing, so it removes nothing
                self.report.warnings.append(f"could not read recent tickets to guess the language ({e.status})")
            if guess:
                cfg["language"] = guess
                put("kept" if old.get("language") == guess else "set", "language", guess)
            elif old.get("language"):
                put("set", "language", "not set: the recent ticket titles give no clear signal")

        if module.epic and module.prefix:
            modules = dict(cfg.get("modules") or {})
            name = module.existing_name if module.existing_name in modules else \
                (module.prefix if module.prefix in modules else None) or module.prefix
            before = modules.get(name, {})
            repos = list(dict.fromkeys(map(normalize_remote, before.get("repos", []))))
            repos += [r.remote for r in self.repos if r.remote and r.remote not in repos]
            modules[name] = {"titlePrefix": module.prefix, "epic": module.epic, "repos": repos}
            cfg["modules"] = modules
            for what, value in (("epic", module.epic), ("titlePrefix", module.prefix), ("repos", repos)):
                put("kept" if before.get(what) == value else "set", f"modules.{name}.{what}",
                    ", ".join(value) if what == "repos" else value)

        order = ("key", "language", "stages", "ticketTypes", "sprintField", "modules")
        cfg = {k: cfg[k] for k in order if k in cfg} | {k: v for k, v in cfg.items() if k not in order}
        self.report.choices += choices
        try:
            config.validate_project(cfg, str(path))
        except ConfigError:
            self.report.warnings.append(f"project {project} is not saved yet: it needs the choices below")
            return
        for how, label, value in lines:
            self.report.put(how, label, value)
        self.save(path, cfg)
        if module.left and module.epic and module.prefix:
            self.leave_module(*module.left)

    def leave_module(self, cfg, name):
        """Take this folder's repositories out of the module they were in, so that the folder matches one module.
        A module left with none is removed: no folder can reach it, and `ticket create` looks a module up by name
        across projects, so it could get a plan for the new one refused."""
        path = self.home / "projects" / f"{cfg['key']}.json"
        new = copy.deepcopy(config.read_json(path))
        here = {r.remote for r in self.repos}
        module = new["modules"][name]
        module["repos"] = [r for r in module["repos"] if normalize_remote(r) not in here]
        label = f"project {cfg['key']}.modules.{name}"
        if module["repos"]:
            self.report.put("set", f"{label}.repos", ", ".join(module["repos"]))
        else:
            del new["modules"][name]
            self.report.put("set", label, "removed: this folder's repositories moved to another project")
        self.save(path, new)

    # ---------- repositories ----------

    def repo_templates(self, project):
        path = self.home / "repos.json"
        stored = stored_templates()
        remotes = [r.remote for r in self.repos if r.remote]
        names = short_names(remotes)
        for key in self.sets:
            target = key.partition(":")[2]
            if target and target not in remotes and target not in names.values():
                raise ConfigError(f"--set {key}: no such repository here; they are {', '.join(names.values())}")

        def forced(kind, remote):
            return next((v for k, v in self.sets.items() if k.partition(":")[0] == kind
                         and k.partition(":")[2] in (remote, names[remote])), self.sets.get(kind))

        cache = []

        def key_re():  # the projects whose keys count; needs the history, so only when a template is missing
            if not cache:
                projects = {k.rsplit("-", 1)[0] for k in self.history_keys()} | ({project} if project else set())
                cache.append(key_pattern(projects))
            return cache[0]

        for repo in self.repos:
            if not repo.remote:
                self.report.warnings.append(f"{repo.path.name} has no origin remote and is skipped")
                continue
            entry = stored.setdefault(repo.remote, {})
            for kind in ("commit", "branch"):
                value = forced(kind, repo.remote) or (None if self.fresh else entry.get(kind))
                if not value:
                    value = (repo_commit_template(repo.subjects, key_re()) if kind == "commit"
                             else repo_branch_template(repo.subjects, repo.branches, key_re()))
                if value:
                    how = "kept" if entry.get(kind) == value else "set"
                    entry[kind] = value
                    self.report.put(how, f"repos.{names[repo.remote]}.{kind}", value)
                else:
                    key = f"{kind}:{names[repo.remote]}" if len(remotes) > 1 else kind
                    what = "how are commit messages written?" if kind == "commit" else "how are branches named?"
                    self.report.choices.append(Choice(
                        key, f"{repo.path.name}: no usable history. {what} (placeholders {{key}} {{type}} {{sprint}} {{summary}})",
                        [], "<template>"))
            if not entry:
                del stored[repo.remote]
        self.save(path, stored)

    # ---------- write ----------

    def stage(self):
        """Write every changed file next to its destination under a .tmp name. Nothing is replaced yet, so a failure
        here leaves the configuration exactly as it was."""
        self.staged, self.temps = [], []
        if self.dry_run:
            return
        for path, data in self.writes.items():
            temp = path.with_name(path.name + ".tmp")
            self.staged.append((temp, path))
            self.temps.append(temp)
            config.write_json(temp, data)

    def commit(self):
        """Replace the files with the staged ones. If one replace fails, every file already replaced is put back
        from a copy taken just before, and the error is raised."""
        replaced, copies = [], []   # replaced: (path, copy or None)
        try:
            for temp, path in self.staged:
                copy = None
                if path.exists():
                    copy = path.with_name(path.name + ".prev")
                    copies.append(copy)
                    shutil.copyfile(path, copy)
                os.replace(temp, path)
                replaced.append((path, copy))
        except BaseException:
            for path, copy in reversed(replaced):
                if copy is None:
                    path.unlink(missing_ok=True)
                else:
                    shutil.copyfile(copy, path)
            raise
        finally:
            for copy in copies:
                copy.unlink(missing_ok=True)

    def discard(self):
        for temp in getattr(self, "temps", []):
            temp.unlink(missing_ok=True)


def run(path, set_args, connect, git, dry_run=False, settings=None, fresh=False):
    """Configure everything for the folder. -> the Report. Raises ConfigError / ApiError on a real failure.
    Every --set and every inference is checked, and every file is staged, before anything on disk changes:
    the credentials rule and the configuration files are committed last.
    `fresh` infers as if nothing were stored for this folder, and writes only once no choice is left: a partial
    save would mix newly detected values with old ones."""
    sets = parse_sets(set_args)
    report = Report(dry_run)
    jira, mytime = connect(dry_run)   # ConfigError when there is no token yet
    repos = git.repositories(path)
    if not repos:
        raise ConfigError(f"{path}: no git repository here or in its sub-folders")

    setup = Setup(jira, mytime, repos, sets, report, dry_run, fresh)
    try:
        setup.profile(jira.me())
        project, module = setup.project_and_module()
        if project:
            setup.project_config(project, module)
        setup.roles(project)
        setup.repo_templates(project)
        setup.save(setup.profile_path, setup.profile_data)
        unfinished = fresh and bool(report.choices)
        if unfinished:
            setup.writes.clear()
            report.warnings.append("nothing is written: a fresh run saves only when no choice is left; "
                                   "run it again with --fresh and every --set together")
        setup.stage()
        how, text = protect_credentials(settings or settings_path(), dry_run or unfinished)
        setup.commit()
    finally:
        setup.discard()
    if how == "invalid":
        report.warnings.append(text)
    else:
        (report.kept if how == "kept" else report.set).insert(0, f"credentials protection = {text}")
    return report


# =====================================================================================================
# Local state: what is configured for a folder, from local files only
# =====================================================================================================

@dataclass
class Local:
    email: str            # the stored Jira email, None when there is no Jira entry (the token itself is never read)
    profile: dict
    repos: list           # the folder's repositories that have an origin remote
    stored: dict          # repos.json
    cfg: dict             # the project config for the folder, None when there is none
    module: str           # its module name
    why: str              # why there is no project or module, when repositories exist but none matches
    role: str
    missing: list         # what stops the folder being usable: the pieces both status and context report


def local_state(path, git):
    """Read every local file once. Reads nothing from the network and never the token.
    An unreadable or invalid file raises ConfigError."""
    missing = []
    email = config.stored_email("jira")
    if not email:
        missing.append("jira credentials")
    profile = config.read_json(config.home() / "profile.json")
    if not profile.get("accountId"):
        missing.append("profile")
    repos = [r for r in git.repositories(path) if r.remote]
    if not repos:
        missing.append("git repository")
    stored = stored_templates()
    cfg = name = why = role = None
    all_projects = config.projects()
    try:
        cfg, name = config.resolve([r.remote for r in repos], all_projects)
    except ConfigError as e:
        if repos:
            why = str(e)
            missing.append("project and module")
    if cfg:
        role = (profile.get("roles") or {}).get(cfg["key"])
        if not role:
            missing.append("role")
    return Local(email, profile, repos, stored, cfg, name, why, role, missing)


def status(path, git, settings=None):
    """-> text. Reads nothing from the network and never the token."""
    state = local_state(path, git)
    lines, missing, profile, cfg = [], list(state.missing), state.profile, state.cfg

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
        lines.append(f"profile: {profile.get('displayName', '-')}, detail {profile.get('ticketDetail', 'full')}"
                     + (f", language {profile['language']}" if profile.get("language") else ""))
    else:
        lines.append("profile: missing (run: adria setup)")

    if not state.repos:
        lines.append(f"folder: no git repository with an origin remote in {path}")
    elif state.why:
        lines.append(f"project: not configured for this folder ({state.why})")
    if cfg:
        module = cfg["modules"][state.module]
        lines.append(f"project: {cfg['key']}, module {state.module}, role {state.role or 'not set'}")
        lines.append(f"  title: {module['titlePrefix']}: <summary>, epic {module['epic']}")
        lines.append("  stages: " + ", ".join(f"{s}={v}" for s, v in cfg["stages"].items()))
        lines.append(f"  sprints: {'yes' if cfg.get('sprintField') else 'no'}"
                     + (f", language {cfg['language']}" if cfg.get("language") else ""))
    for repo in state.repos:
        entry = state.stored.get(repo.remote, {})
        for kind in ("commit", "branch"):
            if entry.get(kind):
                lines.append(f"  {_short(repo.remote)} {kind}: {entry[kind]}")
            else:
                lines.append(f"  {_short(repo.remote)} {kind}: missing")
                missing.append(f"{kind} template of {_short(repo.remote)}")
    lines.append("status: ready" if not missing else
                 f"status: not ready, missing {', '.join(missing)}; run adria setup")
    return "\n".join(lines)


# =====================================================================================================
# Context: the same local state as one answer for the skills and hooks
# =====================================================================================================

def context(path, git):
    """-> dict, every key present, None where unknown. `ready` is the local state having nothing missing."""
    state = local_state(path, git)
    profile, cfg = state.profile, state.cfg
    module = cfg["modules"][state.module] if cfg else None
    return {
        "site": config.site()["jira"]["site"],
        "ready": not state.missing,
        "missing": state.missing,
        "user": {"name": profile.get("displayName") if profile.get("accountId") else None, "role": state.role},
        "project": {"key": cfg["key"], "language": cfg.get("language"), "stages": cfg["stages"],
                    "ticketTypes": cfg["ticketTypes"], "sprints": bool(cfg.get("sprintField"))} if cfg else None,
        "module": {"name": state.module, "titlePrefix": module["titlePrefix"], "epic": module["epic"]} if cfg else None,
        "ticket": {"language": profile.get("language") or (cfg or {}).get("language"),
                   "detail": profile.get("ticketDetail") or "full"},
        "repos": [{"remote": r.remote, "commit": state.stored.get(r.remote, {}).get("commit"),
                   "branch": state.stored.get(r.remote, {}).get("branch")} for r in state.repos],
    }


def render_context(ctx):
    """The context as a few short lines, ending with `ready` or `not ready: <missing>`."""
    def show(value):
        return "unknown" if value is None else value

    user, project, module, ticket = ctx["user"], ctx["project"], ctx["module"], ctx["ticket"]
    lines = [f"site: {ctx['site']}", f"user: {show(user['name'])}, role {show(user['role'])}"]
    if project:
        lines.append(f"project: {project['key']}, {'with' if project['sprints'] else 'no'} sprints, "
                     f"types {', '.join(project['ticketTypes'])}")
        lines.append("stages: " + ", ".join(f"{s}={v}" for s, v in project["stages"].items()))
    else:
        lines.append("project: unknown")
    lines.append(f"module: {module['name']}, title {module['titlePrefix']}: <summary>, epic {module['epic']}"
                 if module else "module: unknown")
    lines.append(f"tickets: language {show(ticket['language'])}, detail {ticket['detail']}")
    for repo in ctx["repos"]:
        lines.append(f"repo {repo['remote']}: commit {show(repo['commit'])}, branch {show(repo['branch'])}")
    lines.append("ready" if ctx["ready"] else f"not ready: {', '.join(ctx['missing'])}")
    return "\n".join(lines)
