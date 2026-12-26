"""The code flow: branch names, commit subjects and pull request links from the conventions setup stored, so that
no skill invents one.

Reads only: local files, local git, and one Jira read per ticket. Each command function returns the lines to print.
A placeholder that cannot be filled stays in the name and a `missing:` line says why: nothing is guessed.
"""
import re
import shlex
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote

from . import config, setup
from .http import ApiError
from .jira import printable

SLUG_MAX = 50
PLACEHOLDER_RE = re.compile(r"\{(%s)\}" % "|".join(setup.PLACEHOLDERS))
CONTRACTION_RE = re.compile(r"(?<=[a-z])['\u2019](?=(?:s|t|re|ve|ll|d|m)\b)")   # can't -> cant; l'accès keeps two words
LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss"})
TICKET_FIELDS = "summary,status,issuetype,assignee,parent,project"
# what each placeholder may stand for when a subject is checked against its template
DEFAULT_BRANCHES = ("main", "master")     # where a repository's default branch is looked for
BASE_NAMES = DEFAULT_BRANCHES + ("develop",)
BITBUCKET = "bitbucket.org/"
PARTS = {"key": r"([A-Z][A-Z0-9]+-\d+)", "type": r"[A-Za-z]+", "sprint": r"\d+", "summary": r"\S.*"}
NOT_CHECKED_RE = re.compile(r'Merge commit |Revert "|(fixup|squash|amend)! ')
MISSING = {
    "sprint": "the sprint number ({key} is in no active sprint whose name ends in a number); pass --sprint N",
    "summary": "the summary words ({key}'s title has no letters or digits usable in a name); type them yourself",
}


@dataclass
class Repo:
    name: str              # short, as setup names it
    remote: str            # normalised
    path: object
    commit: str = None     # stored templates
    branch: str = None


@dataclass
class Folder:
    cfg: dict
    module_name: str
    repos: list

    @property
    def module(self):
        return self.cfg["modules"][self.module_name]


def open_folder(path, git):
    """The configured folder at `path`; the same ConfigError as elsewhere when it is not configured."""
    found = [r for r in git.repositories(path) if r.remote]
    cfg, name = config.resolve([r.remote for r in found], config.projects())
    stored = setup.stored_templates()
    names = setup.short_names([r.remote for r in found])
    repos = [Repo(names[r.remote], r.remote, r.path, stored.get(r.remote, {}).get("commit"),
                  stored.get(r.remote, {}).get("branch")) for r in found]
    return Folder(cfg, name, repos)


def fill(template, values):
    """-> (text, [placeholders left in because `values` has nothing for them])."""
    left = []

    def one(m):
        value = values.get(m.group(1))
        if value:
            return str(value)
        left.append(m.group(1))
        return m.group()

    return PLACEHOLDER_RE.sub(one, template), left


# ---------- the ticket ----------

def read_ticket(jira, cfg, key):
    """The ticket's fields, in one read."""
    fields = TICKET_FIELDS + (f",{cfg['sprintField']}" if cfg.get("sprintField") else "")
    return jira.issue(key, fields)["fields"]


def type_word(fields):
    return "bugfix" if fields["issuetype"]["name"].lower() in ("bug", "bogue", "anomalie") else "feature"


def sprint_number(cfg, fields):
    """The number ending the name of the ticket's active sprint, None when there is not exactly one."""
    sprints = fields.get(cfg.get("sprintField")) or []
    numbers = {m.group(1) for s in sprints if s.get("state") == "active"
               and (m := re.search(r"(\d+)\s*$", s.get("name") or ""))}
    return numbers.pop() if len(numbers) == 1 else None


def title_of(fields, prefix):
    """The ticket's summary without the module's title prefix."""
    return re.sub(r"^\s*%s\s*:\s*" % re.escape(prefix), "", fields["summary"], flags=re.I).strip()


def slug(text):
    """Lower-case ASCII words joined by hyphens, at most SLUG_MAX characters, cut between words."""
    text = unicodedata.normalize("NFKD", CONTRACTION_RE.sub("", text.lower()).translate(LIGATURES))
    words = re.sub(r"[^a-z0-9]+", "-", text.encode("ascii", "ignore").decode()).strip("-")
    if len(words) <= SLUG_MAX:
        return words
    head = words[:SLUG_MAX + 1]
    return head.rsplit("-", 1)[0] if "-" in head else words[:SLUG_MAX]


def _missing_lines(left, key):
    return [f"missing: {MISSING[name].format(key=key)}" for name in dict.fromkeys(left)]


# ---------- commit messages ----------

def commit_messages(folder, connect, key, summary, type_=None, sprint=None):
    """The subject to commit with in each repository. `connect` builds the Jira client: it is called, and the ticket
    read, only when a template needs something only the ticket knows."""
    wanted = {name for repo in folder.repos for name in PLACEHOLDER_RE.findall(repo.commit or "")}
    values = {"key": key, "summary": summary, "type": type_, "sprint": sprint}
    if ("type" in wanted and not type_) or ("sprint" in wanted and not sprint):
        fields = read_ticket(connect(), folder.cfg, key)
        values.update(type=type_ or type_word(fields), sprint=sprint or sprint_number(folder.cfg, fields))
    lines, left = [], []
    for repo in folder.repos:
        if not repo.commit:
            lines.append(f"{repo.name}: no commit template stored; run: adria setup")
            continue
        subject, unfilled = fill(repo.commit, values)
        left += unfilled
        lines.append(f"{repo.name}: {subject}")
    return lines + _missing_lines(left, key)


def subject_of(message):
    """The subject as git reads it: the first paragraph, on one line."""
    first = re.split(r"\n[ \t]*\n", message.strip())[0]
    return " ".join(line.strip() for line in first.splitlines())


def check_message(folder, repo, message, branch_name):
    """What is wrong with a commit message in this repository, [] when nothing is. Local files and the branch name
    only: the commit hook runs this."""
    subject = subject_of(message)
    if setup.is_merge(subject) or NOT_CHECKED_RE.match(subject):
        return []
    if not repo.commit:
        return [f"no commit template is stored for {repo.name}, so the message is not checked; run: adria setup"]
    project = folder.cfg["key"]
    in_branch = setup.key_pattern({project}).search(branch_name or "")
    branch_key = in_branch.group() if in_branch else None
    pattern = "".join(PARTS[piece] if i % 2 else re.escape(piece)
                      for i, piece in enumerate(PLACEHOLDER_RE.split(repo.commit)))
    fits = re.fullmatch(pattern, subject)
    keys = list(fits.groups()) if fits else [m.group() for m in setup.ANY_KEY_RE.finditer(subject)]
    ours = [k for k in keys if k.rsplit("-", 1)[0] == project]
    problems = []
    if not fits:
        word = setup.TYPE_RE.search(branch_name or "")
        example, _ = fill(repo.commit, {"key": branch_key or f"{project}-123", "sprint": "1",
                                        "type": word.group() if word else "feature", "summary": "Say what changed"})
        problems.append(f'the subject does not fit the commit template of {repo.name}, "{repo.commit}"; '
                        f'for example "{example}"')
    if not keys:
        problems.append("the subject has no ticket key")
    elif not ours:
        problems.append(f"{keys[0]} is not a {project} ticket")
    elif branch_key and branch_key not in ours:
        problems.append(f"the subject says {ours[0]} but the branch {branch_name} is for {branch_key}")
    return problems


def commit_check(folder, git, path, message):
    if len(folder.repos) != 1:
        raise config.ConfigError(f"{path} holds several repositories ({', '.join(r.name for r in folder.repos)}); "
                                 "give the folder of one")
    repo = folder.repos[0]
    problems = check_message(folder, repo, message, git.current_branch(repo.path))
    return [f"warning: {p}" for p in problems] or ["ok"]


# ---------- pull request ----------

def base_branch(git, path):
    """develop when the repository has it, else its default branch, from local git only. None when unknown."""
    if git.has_branch(path, "develop"):
        return "develop"
    return git.default_branch(path) or next((n for n in DEFAULT_BRANCHES if git.has_branch(path, n)), None)


def protected_branches(git, path):
    """Never a pull request's source, so never named in a push command, whatever --base says: the usual base names
    and this repository's own default and base branches."""
    return {*BASE_NAMES, git.default_branch(path), base_branch(git, path)}


def pull_request_url(remote, source, base):
    """The page that opens a pull request, None when the host is not Bitbucket Cloud. Known from community reports,
    not from official documentation; it cannot carry a title or a description."""
    if not remote.startswith(BITBUCKET) or remote.count("/") != 2:
        return None
    return (f"https://{remote}/pull-requests/new?source={quote(source, safe='')}"
            f"&dest={quote(base, safe='')}&t=1")


def _pushed(state, source):
    name = shlex.quote(source)   # the line is run as written, and git allows ; & $ in a branch name
    if state is None:
        return f"no (run: git push -u origin {name})"
    ahead, behind = state
    if ahead and behind:
        return (f"no, {ahead} commit(s) not on the remote, which has {behind} this clone does not; "
                "pull or rebase first")
    if ahead:
        return f"no, {ahead} commit(s) not on the remote (run: git push origin {name})"
    return f"yes (the remote has {behind} commit(s) this clone does not)" if behind else "yes"


def pull_requests(folder, git, connect, base=None, ticket=None, type_=None, sprint=None):
    """What the user needs to open the pull request of each repository that is on a work branch. Pushes nothing."""
    project, prefix = folder.cfg["key"], folder.module["titlePrefix"]
    tickets, jira = {}, None
    lines, left, key_left, found = [], [], None, False
    for repo in folder.repos:
        source = git.current_branch(repo.path)
        if not source:
            lines.append(f"{repo.name}: not on a branch")
            continue
        dest = base or base_branch(git, repo.path)
        if source == dest:
            continue
        if source in protected_branches(git, repo.path):
            lines.append(f"{repo.name}: on {source}, not a work branch")
            continue
        found = True
        if not dest:
            lines.append(f"{repo.name}: on {source}, but no base branch is found; pass --base NAME")
            continue
        lines.append(f"{repo.name}: {source} -> {dest}")
        in_branch = setup.key_pattern({project}).search(source)
        key = ticket or (in_branch.group() if in_branch else None)
        if not key:
            lines.append(f"  ticket: no {project} key in the branch name; pass --ticket KEY")
        else:
            if key not in tickets:
                jira = jira or connect()
                try:
                    tickets[key] = read_ticket(jira, folder.cfg, key)
                except ApiError as e:
                    if e.status != 404:
                        raise
                    tickets[key] = None
            fields = tickets[key]
            if fields is None:
                lines.append(f"  ticket: {key} could not be read (HTTP 404)")
            else:
                lines.append(f"  ticket: {key} {printable(fields['summary'])}")
                if repo.commit:
                    title, unfilled = fill(repo.commit, {
                        "key": key, "summary": printable(title_of(fields, prefix)), "type": type_ or type_word(fields),
                        "sprint": sprint or sprint_number(folder.cfg, fields)})
                    left, key_left = left + unfilled, key if unfilled else key_left
                    lines.append(f"  title: {title}")
                else:
                    lines.append("  title: no commit template stored; run: adria setup")
        url = pull_request_url(repo.remote, source, dest)
        lines.append(f"  open: {url}" if url
                     else f"  open: no pull request link is known for {repo.remote.split('/')[0]}")
        lines.append(f"  pushed: {_pushed(git.ahead_behind(repo.path, source), source)}")
    if not found:
        lines.append("nothing to open: no repository is on a work branch")
    return lines + _missing_lines(left, key_left)


# ---------- branch ----------

def branch(folder, jira, key, account_id, type_=None, sprint=None):
    cfg, module = folder.cfg, folder.module
    fields = read_ticket(jira, cfg, key)
    lines, left = [], []
    wrong = []
    if (fields.get("assignee") or {}).get("accountId") != (account_id or jira.me()["accountId"]):
        wrong.append("is not assigned to you")
    if fields["project"]["key"] != cfg["key"] or (fields.get("parent") or {}).get("key") != module["epic"]:
        wrong.append(f"is not in module {folder.module_name} (epic {module['epic']})")
    if wrong:
        lines.append(f"warning: {key} " + " and ".join(wrong))
    lines.append(f"{key}: {printable(fields['summary'])} ({fields['issuetype']['name']}, {fields['status']['name']})")
    values = {"key": key, "type": type_ or type_word(fields), "sprint": sprint or sprint_number(cfg, fields),
              "summary": slug(title_of(fields, module["titlePrefix"]))}
    for repo in folder.repos:
        if not repo.branch:
            lines.append(f"  {repo.name}: no branch template stored; run: adria setup")
            continue
        name, unfilled = fill(repo.branch, values)
        left += unfilled
        lines.append(f"  {repo.name}: {name}")
    return lines + _missing_lines(left, key)
