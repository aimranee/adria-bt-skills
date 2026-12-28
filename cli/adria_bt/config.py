"""Where configuration lives and how a folder maps to a project module.

Repository (committed):  config/site.json            site-wide constants
Per user (never committed), under ~/.claude/adria-bt/ or $ADRIA_BT_HOME:
    credentials.json     API tokens
    projects/<KEY>.json  one Jira project: stages, ticket types, sprint field, modules
    state.json           the plugin version the last session saw
"""
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
STAGES = ("todo", "doing", "review", "done")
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
    if not re.fullmatch(r"[A-Z][A-Z0-9]+", str(cfg.get("key", ""))):
        errors.append("key must be a Jira project key")
    missing = [s for s in STAGES if not (cfg.get("stages") or {}).get(s)]
    if missing:
        errors.append(f"stages missing: {', '.join(missing)}")
    if not cfg.get("ticketTypes"):
        errors.append("ticketTypes must list at least one issue type")
    for name, module in (cfg.get("modules") or {}).items():
        for field in ("titlePrefix", "epic"):
            if not module.get(field):
                errors.append(f"module {name}: {field} missing")
    if errors:
        raise ConfigError(f"{source}: " + "; ".join(errors))
    return cfg


def projects():
    folder = home() / "projects"
    found = {}
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        cfg = validate_project(_load(path), str(path))
        found[cfg["key"]] = cfg
    return found


def project(key):
    cfg = projects().get(key)
    if cfg is None:
        raise ConfigError(f"project {key} is not configured; run setup")
    return cfg


# ---------- folder -> module ----------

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


def _remote(path):
    try:
        r = subprocess.run(["git", "-C", str(path), "remote", "get-url", "origin"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return normalize_remote(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


def remotes(path):
    """The folder's own remote, or its immediate sub-folders' remotes when it only groups repositories."""
    path = Path(path)
    own = _remote(path) if (path / ".git").exists() else None
    if own:
        return [own]
    children = [c for c in sorted(path.iterdir()) if c.is_dir() and (c / ".git").exists()] if path.is_dir() else []
    return [r for r in (_remote(c) for c in children) if r] or ([r] if (r := _remote(path)) else [])


def resolve(found_remotes, all_projects):
    """-> (project config, module name) for these remotes, or ConfigError."""
    matches = {(cfg["key"], name)
               for cfg in all_projects.values() for name, module in (cfg.get("modules") or {}).items()
               for repo in module.get("repos", []) if normalize_remote(repo) in found_remotes}
    if len(matches) != 1:
        what = "no configured module" if not matches else f"several modules {sorted(matches)}"
        raise ConfigError(f"{what} for {', '.join(found_remotes) or 'this folder (no git remote)'}; run setup")
    key, name = next(iter(matches))
    return all_projects[key], name
