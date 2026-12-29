"""Where configuration lives, and how a repository's remote is named.

Repository (committed):  config/site.json            site-wide constants
Per user (never committed), under ~/.claude/adria-bt/ or $ADRIA_BT_HOME:
    credentials.json     API tokens
    profile.json         who the user is, their roles, the reachable projects, language and detail
    projects/<KEY>.json  one Jira project: stages, ticket types, sprint field, language
    repos.json           the commit and branch templates a user stored, per repository
    state.json           the plugin version the last session saw
"""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
STAGES = ("todo", "doing", "review", "done")
MOVABLE_STAGES = ("doing", "review")   # the only ones a ticket is moved to; null stored for one: never moved there
PROJECT_KEY_RE = re.compile(r"[A-Z][A-Z0-9]+")   # fullmatch: a key names a file and goes into URLs and JQL
# A Bitbucket Cloud host, then the path. A port is digits followed by two path segments; in the scp form
# `host:123/repo` the digits are a workspace.
BITBUCKET_HOST_RE = re.compile(r"(?:(?:ssh|altssh)\.)?bitbucket\.org(?::\d+(?=/[^/]+/[^/]))?[:/]+(.+)", re.I)


class ConfigError(Exception):
    pass


def home():
    return Path(os.environ.get("ADRIA_BT_HOME") or Path.home() / ".claude" / "adria-bt")


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{path}: invalid JSON ({e})")


def site():
    return _load(ROOT / "config" / "site.json")


def manifest():
    """The plugin's own manifest: the version that is running."""
    return _load(MANIFEST)


def read_json(path):
    """The JSON file's content, {} when it does not exist."""
    return _load(path) if Path(path).exists() else {}


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------- credentials ----------

def credentials(service):
    path = home() / "credentials.json"
    entry = _load(path).get(service) if path.exists() else None
    if not entry:
        raise ConfigError(f"no {service} credentials; run: adria auth set {service}")
    return entry["email"], entry["token"]


def stored_email(service):
    """The email stored for a service, None when there is none. Never the token."""
    path = home() / "credentials.json"
    entry = _load(path).get(service) if path.exists() else None
    return (entry or {}).get("email")


def save_credentials(service, email, token):
    path = home() / "credentials.json"
    data = _load(path) if path.exists() else {}
    data[service] = {"email": email, "token": token}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # owner-only where the OS honours it; a no-op on Windows
    except OSError:
        pass


# ---------- projects ----------

def validate_project(cfg, source="project config"):
    errors = []
    if not PROJECT_KEY_RE.fullmatch(str(cfg.get("key", ""))):
        errors.append("key must be a Jira project key")
    stages = cfg.get("stages") or {}   # partial: a stage that is absent is not decided yet
    if not isinstance(stages, dict):
        errors.append("stages must be an object")
    else:
        for stage in STAGES:
            value = stages.get(stage)
            never = value is None and (stage not in stages or stage in MOVABLE_STAGES)
            if not never and not (isinstance(value, str) and value):
                errors.append(f"stage {stage} must be a status name"
                              + (" or null" if stage in MOVABLE_STAGES else ""))
    if not cfg.get("ticketTypes"):
        errors.append("ticketTypes must list at least one issue type")
    if errors:
        raise ConfigError(f"{source}: " + "; ".join(errors))
    return cfg


def stored_project_keys():
    """The keys of the projects that have a file, from the file names alone."""
    folder = home() / "projects"
    names = [p.stem for p in folder.glob("*.json")] if folder.exists() else []
    return sorted(n for n in names if PROJECT_KEY_RE.fullmatch(n))


def projects():
    folder = home() / "projects"
    found = {}
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        cfg = validate_project(_load(path), str(path))
        found[cfg["key"]] = cfg
    return found


def project_path(key):
    if not PROJECT_KEY_RE.fullmatch(key):
        raise ConfigError(f"{key!r} is not a Jira project key")
    return home() / "projects" / f"{key}.json"


def project(key):
    """The stored configuration of one project, None when it has none yet. Only its own file is read."""
    path = project_path(key)
    if not path.exists():
        return None
    cfg = validate_project(_load(path), str(path))
    if cfg["key"] != key:
        raise ConfigError(f"{path}: the key in it is {cfg['key']}, not {key}")
    return cfg


# ---------- repositories ----------

def normalize_remote(url):
    """https://user@host/a/b.git, git@host:a/b.git and ssh://git@host/a/b all become host/a/b.
    Every host Bitbucket Cloud answers on (ssh.bitbucket.org, altssh.bitbucket.org:443) becomes bitbucket.org."""
    url = url.strip()
    url = re.sub(r"^[a-z+]+://", "", url, flags=re.I)
    url = re.sub(r"^[^/]*@", "", url)   # up to the last @ before the path: no part of a credential may survive
    bitbucket = BITBUCKET_HOST_RE.match(url.rstrip("/"))
    if bitbucket:
        url = f"bitbucket.org/{bitbucket.group(1)}"
    elif re.match(r"^[^/]+:[^/0-9]", url):
        url = url.replace(":", "/", 1)
    return re.sub(r"\.git$", "", url.rstrip("/")).lower()
