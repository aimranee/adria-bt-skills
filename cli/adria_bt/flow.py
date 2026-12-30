"""The code flow: branch names, commit subjects and pull request links from each repository's conventions, so that
no skill invents one, and the base each branch goes back to, from the repository's own branches.

Reads only: local files, local git, and one Jira read per ticket, the project being the one of the ticket's key
(its configuration is detected and stored at its first use). Each command function returns the lines to print.
A placeholder that cannot be filled stays in the name and a `missing:` line says why: nothing is guessed.
"""
import re
import shlex
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote

from . import config, setup
from .http import ApiError
from .jira import Refused, printable, project_of

SLUG_MAX = 50
PLACEHOLDER_RE = re.compile(r"\{(%s)\}" % "|".join(setup.PLACEHOLDERS))
CONTRACTION_RE = re.compile(r"(?<=[a-z])['\u2019](?=(?:s|t|re|ve|ll|d|m)\b)")   # can't -> cant; l'accès keeps two words
LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss"})
TICKET_FIELDS = "summary,status,issuetype,assignee,parent,project"
# what each placeholder may stand for when a subject is checked against its template
BUG_TYPES = ("bug", "bogue", "anomalie")
# Jira's usual names, French ones without their accents
ORDINARY_TYPES = ("story", "user story", "recit", "task", "tache", "improvement", "amelioration", "new feature",
                  "nouvelle fonctionnalite", "sub-task", "subtask", "sous-tache")
BRANCH_WORD_RE = re.compile(r"(%s)[/_-]" % "|".join(setup.CHANGE_WORDS))
DEFAULT_BRANCHES = ("main", "master")     # where a repository's default branch is looked for
# the last part of a shared branch's name: a line of work, or an environment everything gets merged into
SHARED_NAMES = DEFAULT_BRANCHES + ("develop", "dev", "trunk")
ENVIRONMENTS = ("staging", "preprod", "preproduction", "prod", "production", "uat", "recette", "integration", "qa",
                "test")
RELEASE_RE = re.compile(r"""                 # matched against one part of a branch's name
      ^(?: releases?$ | release[-_.]?\d )     # release, releases, or a version: release1.0.4, release-2.1, release_3
    | [_-]release (?=(?:[-_.]?\d.*)?$)        # or ending in it: Billing_release17.1, app-release-2
    """, re.I | re.X)
OTHERS_MAX = 10
ALTERNATIVES_MAX = 3
SAFE_NAME_RE = re.compile(r"(?!-)[\w./+@-]+")     # what a base's name may hold, accented letters included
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
    commit: str = None     # templates, stored or read from the history
    branch: str = None


@dataclass
class Folder:
    repos: list
    projects: list         # the keys of the reachable projects: what reads as a ticket key

    def key_in(self, text):
        """The first ticket key of a reachable project in a branch name, None when there is none."""
        pattern = setup.key_pattern(self.projects)
        found = pattern.search(text or "") if pattern else None
        return found.group() if found else None


def open_folder(path, git):
    """The repositories at `path` with their templates. ConfigError when there is none with an origin."""
    found = [r for r in git.repositories(path) if r.remote]
    if not found:
        raise config.ConfigError(f"{path}: no git repository with an origin remote here or in its sub-folders")
    projects = [p["key"] for p in setup.reachable_projects()]
    stored, key_re = setup.stored_templates(), setup.key_pattern(projects)
    names = setup.short_names([r.remote for r in found])
    repos = [Repo(names[r.remote], r.remote, r.path, **setup.templates(r, stored, key_re)) for r in found]
    return Folder(repos, projects)


def _none_found(kind, name):
    return f"no {kind} template stored or found in the history; run: adria repo set --repo {name} --{kind} TEMPLATE"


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
    return "bugfix" if fields["issuetype"]["name"].lower() in BUG_TYPES else "feature"


def type_is_unsure(fields):
    """Whether the issue type's name is neither a known bug nor a known other kind of work."""
    name = unicodedata.normalize("NFKD", fields["issuetype"]["name"].lower())
    name = "".join(c for c in name if not unicodedata.combining(c))
    return name not in BUG_TYPES + ORDINARY_TYPES


def keyless_word(branch_name):
    """The change word of a branch that carries no ticket key at all, None for any other. It settles the type word
    only for an issue type that does not say."""
    word = BRANCH_WORD_RE.match(branch_name or "")
    return word.group(1) if word and not setup.ANY_KEY_RE.search(branch_name) else None


def type_from(fields, branch_name):
    """The {type} word of a ticket whose own branch decides nothing."""
    return (type_is_unsure(fields) and keyless_word(branch_name)) or type_word(fields)


def branch_word(branch_name, key):
    """The change word the ticket's own branch starts with: what it was made with. None for any other branch."""
    name = branch_name or ""
    word = BRANCH_WORD_RE.match(name)
    whole_key = re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(key), name)
    return word.group(1) if word and whole_key else None


def sprint_number(cfg, fields):
    """The number ending the name of the ticket's active sprint, None when there is not exactly one."""
    sprints = fields.get(cfg.get("sprintField")) or []
    numbers = {m.group(1) for s in sprints if s.get("state") == "active"
               and (m := re.search(r"(\d+)\s*$", s.get("name") or ""))}
    return numbers.pop() if len(numbers) == 1 else None


def title_of(fields):
    """The ticket's summary without its title prefix. In a service desk there is none: a client wrote the title, and
    what stands before a colon is what the ticket is about."""
    summary = fields["summary"]
    desk = (fields.get("project") or {}).get("projectTypeKey") == "service_desk"
    return (summary.partition(":")[2] if not desk and setup.title_prefix(summary) else summary).strip()


def slug(text):
    """Lower-case ASCII words joined by hyphens, at most SLUG_MAX characters, cut between words and never right after a
    lone letter: "dans l'e-mail" is cut to "dans", not "dans-l-e"."""
    text = unicodedata.normalize("NFKD", CONTRACTION_RE.sub("", text.lower()).translate(LIGATURES))
    words = re.sub(r"[^a-z0-9]+", "-", text.encode("ascii", "ignore").decode()).strip("-")
    if len(words) <= SLUG_MAX:
        return words
    head = words[:SLUG_MAX + 1]
    return re.sub(r"(-[a-z])+$", "", head.rsplit("-", 1)[0]) if "-" in head else words[:SLUG_MAX]


def _missing_lines(left, key):
    return [f"missing: {MISSING[name].format(key=key)}" for name in dict.fromkeys(left)]


# ---------- commit messages ----------

def commit_messages(folder, git, connect, key, summary, type_=None, sprint=None):
    """The subject to commit with in each repository. The {type} word is `type_`, else the one the ticket's branch
    checked out there starts with, else the ticket type's. `connect` builds the Jira client: it is called, and the
    ticket read, only when a template needs something only the ticket knows."""
    wanted = [set(PLACEHOLDER_RE.findall(repo.commit or "")) for repo in folder.repos]
    branches = [git.current_branch(repo.path) if "type" in names and not type_ else None
                for repo, names in zip(folder.repos, wanted)]
    words = [type_ or branch_word(source, key) for source in branches]
    untyped = any("type" in names and not word for names, word in zip(wanted, words))
    values = {"key": key, "summary": summary, "sprint": sprint}
    fields = None
    if untyped or (not sprint and any("sprint" in names for names in wanted)):
        jira = connect()
        cfg = setup.load_project(lambda: jira, project_of(key), sprints=any("sprint" in names for names in wanted))
        fields = read_ticket(jira, cfg, key)
        values["sprint"] = sprint or sprint_number(cfg, fields)
    lines, left = [], []
    for repo, word, source in zip(folder.repos, words, branches):
        if not repo.commit:
            lines.append(f"{repo.name}: {_none_found('commit', repo.name)}")
            continue
        subject, unfilled = fill(repo.commit, {**values, "type": word or (fields and type_from(fields, source))})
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
        return [f"no commit template is stored for {repo.name} or found in its history, so the message is not checked; "
                f"run: adria repo set --repo {repo.name} --commit TEMPLATE"]
    branch_key = folder.key_in(branch_name)
    pattern = "".join(PARTS[piece] if i % 2 else re.escape(piece)
                      for i, piece in enumerate(PLACEHOLDER_RE.split(repo.commit)))
    fits = re.fullmatch(pattern, subject)
    keys = list(fits.groups()) if fits else [m.group() for m in setup.ANY_KEY_RE.finditer(subject)]
    ours = [k for k in keys if not folder.projects or project_of(k) in folder.projects]
    problems = []
    if not fits:
        word = setup.TYPE_RE.search(branch_name or "")
        other = f"{folder.projects[0] if folder.projects else 'ABC'}-123"
        example, _ = fill(repo.commit, {"key": branch_key or other, "sprint": "1",
                                        "type": word.group() if word else "feature", "summary": "Say what changed"})
        problems.append(f'the subject does not fit the commit template of {repo.name}, "{repo.commit}"; '
                        f'for example "{example}"')
    if not keys:
        problems.append("the subject has no ticket key")
    elif not ours:
        problems.append(f"{keys[0]} is not a ticket of a project you can see")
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
    """The base of a repository that has no nearer one: develop when it has it, else its default branch, from local
    git only. None when unknown."""
    if git.has_branch(path, "develop"):
        return "develop"
    return git.default_branch(path) or next((n for n in DEFAULT_BRANCHES if git.has_branch(path, n)), None)


def kind(name, default=None):
    """'work', 'shared' or 'unclear', from the name alone and the repository's default branch. The first rule that
    applies decides:
    1. the default branch, or a last part naming a shared line: shared.
    2. a change word as a part before the release, and never as the last part: work.
    3. a last part naming an environment: shared.
    4. a release part: shared, unless a ticket key comes before the release inside that part.
    5. a ticket key: work. Else unclear."""
    parts = name.split("/")
    if name == default or parts[-1].lower() in SHARED_NAMES:
        return "shared"
    release = next((i for i, part in enumerate(parts) if RELEASE_RE.search(part)), None)
    before = parts[:-1] if release is None else parts[:release]
    if any(part.lower() in setup.CHANGE_WORDS for part in before):
        return "work"
    if parts[-1].lower() in ENVIRONMENTS:
        return "shared"
    if release is None:
        return "work" if setup.ANY_KEY_RE.search(name) else "unclear"
    key = setup.ANY_KEY_RE.search(parts[release])
    return "work" if key and key.start() < RELEASE_RE.search(parts[release]).start() else "shared"


def safe_name(name):
    """Whether a branch can be named as a base. An agent puts a base into git commands as it is, and a branch name on
    origin is written by others: nothing a shell or git could read as something else."""
    if not SAFE_NAME_RE.fullmatch(name or "") or name in ("HEAD", "@") or ".." in name:
        return False
    # no part may start with a dot or end with a dot or `.lock`; an empty part is `//` or a `/` at either end
    return all(part and not part.startswith(".") and not part.endswith((".", ".lock")) for part in name.split("/"))


@dataclass
class Base:
    """Where a branch goes back to. `how` is 'shared' (the branch itself), 'recorded' or 'nearest'."""
    name: str = None
    how: str = None
    tied: tuple = ()      # the shared branches that fit equally well, when that is why there is no name
    alternatives: tuple = ()      # the next nearest, when the name is a guess from history that needs confirming


def base_of(git, path, source):
    """The base of the checked out branch `source`, from local git only: itself when it is shared, else the base
    recorded in git config while origin has it, else the nearest shared branch of origin that is not an environment.
    Only a safe_name is ever given."""
    default = git.default_branch(path)
    if kind(source, default) == "shared":
        return Base(source, "shared") if safe_name(source) else Base()
    origin = [b for b in git.origin_branches(path) if safe_name(b)]
    recorded = git.recorded_base(path, source)
    if recorded != source and recorded in origin:
        return Base(recorded, "recorded")
    today = base_branch(git, path)
    if not safe_name(today):
        today = None
    # everything gets merged into an environment, so none is a candidate unless it is the default branch
    candidates = [b for b in origin if kind(b, default) == "shared"
                  and (b == default or b.split("/")[-1].lower() not in ENVIRONMENTS)]
    if not candidates:
        return Base(today, "nearest") if today else Base()
    hotfix = "hotfix" in source.lower().split("/")
    # A client's line may be named like an environment (acme/prod) or like nothing known (clients/acme): never chosen,
    # but named when it may be the real one. An environment of the whole product (staging) holds everyone's work, so it
    # is one only for a hotfix.
    doubtful = {b: k for b in origin if b not in candidates and b != source and (k := kind(b, default)) != "work"
                and (k == "unclear" or "/" in b or hotfix)}
    counts = _distances(git, path, [*candidates, *doubtful])
    ranked = sorted((b for b in candidates if b in counts), key=counts.get)   # nearest first; origin's order in a tie
    nearest = [b for b in ranked if counts[b] == counts[ranked[0]]]
    chosen = today if today in nearest else nearest[0] if len(nearest) == 1 else None
    if not chosen:
        return Base(tied=tuple(nearest))
    # merges can make the count point at the wrong branch: with a line besides the usual ones, or for a hotfix, which
    # may come from the released code, the name is a guess
    unreleased = hotfix and chosen not in DEFAULT_BRANCHES
    released = [b for b in ranked if b in DEFAULT_BRANCHES] if unreleased else []
    limit = {"shared": float("inf") if unreleased else counts[chosen], "unclear": counts[chosen] - 1}
    closer = sorted((b for b, k in doubtful.items() if b in counts and counts[b] <= limit[k]),
                    key=lambda b: (doubtful[b], counts[b]))      # 'shared' sorts before 'unclear'
    guess = any(b not in (default, today, *DEFAULT_BRANCHES) for b in candidates)
    others = [b for b in ranked if b != chosen and b not in released] if guess else []
    return Base(chosen, "nearest", alternatives=tuple((released + closer + others)[:ALTERNATIVES_MAX]))


def _distances(git, path, names):
    """{branch: its distance}, without those that cannot be counted. One git process each, so a few at a time."""
    with ThreadPoolExecutor(8) as pool:
        return {b: n for b, n in zip(names, pool.map(lambda b: git.distance(path, b), names)) if n is not None}


def _to_confirm(base):
    return f"to confirm, could also be {', '.join(base.alternatives)}"


def _base_lines(git, path, name, every):
    source = git.current_branch(path)
    default, origin = git.default_branch(path), git.origin_branches(path)
    named = {source}      # what the first line says is not listed again
    if not source:
        line = f"{name}: not on a branch"
    else:
        found = base_of(git, path, source)
        named |= {found.name, *found.tied}
        line = f"{name}: on {printable(source)} ({kind(source, default)}), "
        if found.how == "shared":
            line += f"base {found.name}" + ("" if source in origin else ", not on origin")
        elif found.name:
            line += f"base {found.name}, {found.how}" + (f"; {_to_confirm(found)}" if found.alternatives else "")
        elif found.tied:
            line += f"no base: {', '.join(found.tied)} fit equally"
        else:
            line += "no base found"
    others = [b for b in origin if b not in named and safe_name(b) and kind(b, default) == "shared"]
    if not others:
        return [line]
    shown = len(others) if every else OTHERS_MAX
    more = f", and {len(others) - shown} more" if len(others) > shown else ""
    return [line, f"  other shared branches: {', '.join(others[:shown])}{more}"]


def _local_line(git, path):
    """What is known of a repository without an origin: there is no base to give."""
    source = git.current_branch(path)
    where = f"on {printable(source)} ({kind(source)})" if source else "not on a branch"
    return f"{path.name}: {where}, no origin"


def bases(git, path, every=False):
    """The checked out branch of each repository and the base it goes back to. Git only: no configuration, no Jira.
    `every` lists all the other shared branches, however many."""
    repos = git.repositories(path)
    if not repos:
        raise config.ConfigError(f"{path}: no git repository here or in its sub-folders")
    names = setup.short_names([r.remote for r in repos if r.remote])
    lines = []
    for repo in repos:
        lines += (_base_lines(git, repo.path, names[repo.remote], every) if repo.remote
                  else [_local_line(git, repo.path)])
    return lines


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
    tickets, jira = {}, None
    lines, left, key_left, found = [], [], None, False
    for repo in folder.repos:
        source = git.current_branch(repo.path)
        if not source:
            lines.append(f"{repo.name}: not on a branch")
            continue
        if source == (base or base_branch(git, repo.path)):    # on the usual base: nothing to say
            continue
        # a shared branch is never a source, so never named in a push command, whatever --base says
        if kind(source, git.default_branch(repo.path)) == "shared":
            lines.append(f"{repo.name}: on {printable(source)}, not a work branch")
            continue
        found = True
        if base and base not in git.origin_branches(repo.path):
            raise Refused(f"{repo.name}: origin has no branch {base} as last fetched; run git fetch origin there, "
                          "or pass another --base")
        target = Base(base) if base else base_of(git, repo.path, source)
        dest = target.name
        if not dest:
            tied = f" ({', '.join(target.tied)} fit equally)" if target.tied else ""
            lines.append(f"{repo.name}: on {printable(source)}, but no base branch is found; pass --base NAME{tied}")
            continue
        lines.append(f"{repo.name}: {printable(source)} -> {dest}")
        if target.alternatives:
            lines.append(f"  base: {_to_confirm(target)}")
        key = ticket or folder.key_in(source)
        if not key:
            lines.append("  ticket: no reachable ticket key in the branch name; pass --ticket KEY")
        else:
            if key not in tickets:
                jira = jira or connect()
                cfg = setup.load_project(lambda: jira, project_of(key), sprints="{sprint}" in (repo.commit or ""))
                try:
                    tickets[key] = cfg, read_ticket(jira, cfg, key)
                except ApiError as e:
                    if e.status != 404:
                        raise
                    tickets[key] = cfg, None
            cfg, fields = tickets[key]
            if fields is None:
                lines.append(f"  ticket: {key} could not be read (HTTP 404)")
            else:
                lines.append(f"  ticket: {key} {printable(fields['summary'])}")
                if repo.commit:
                    title, unfilled = fill(repo.commit, {
                        "key": key, "summary": printable(title_of(fields)),
                        "type": type_ or branch_word(source, key) or type_from(fields, source),
                        "sprint": sprint or sprint_number(cfg, fields)})
                    left, key_left = left + unfilled, key if unfilled else key_left
                    lines.append(f"  title: {title}")
                else:
                    lines.append(f"  title: {_none_found('commit', repo.name)}")
        url = pull_request_url(repo.remote, source, dest)
        lines.append(f"  open: {url}" if url
                     else f"  open: no pull request link is known for {repo.remote.split('/')[0]}")
        lines.append(f"  pushed: {_pushed(git.ahead_behind(repo.path, source), source)}")
    if not found:
        lines.append("nothing to open: no repository is on a work branch")
    return lines + _missing_lines(left, key_left)


# ---------- branch ----------

def branch(folder, jira, key, account_id, type_=None, sprint=None):
    cfg = setup.load_project(lambda: jira, project_of(key),
                             sprints=any("{sprint}" in (r.branch or "") for r in folder.repos))
    fields = read_ticket(jira, cfg, key)
    lines, left = [], []
    if (fields.get("assignee") or {}).get("accountId") != (account_id or jira.me()["accountId"]):
        lines.append(f"warning: {key} is not assigned to you")
    lines.append(f"{key}: {printable(fields['summary'])} "
                 f"({printable(fields['issuetype']['name'])}, {printable(fields['status']['name'])})")
    values = {"key": key, "type": type_ or type_word(fields), "sprint": sprint or sprint_number(cfg, fields),
              "summary": slug(title_of(fields))}
    for repo in folder.repos:
        if not repo.branch:
            lines.append(f"  {repo.name}: {_none_found('branch', repo.name)}")
            continue
        name, unfilled = fill(repo.branch, values)
        left += unfilled
        lines.append(f"  {repo.name}: {name}")
    if not type_ and any("{type}" in (r.branch or "") for r in folder.repos) and type_is_unsure(fields):
        lines.append(f'type: to confirm, "{printable(fields["issuetype"]["name"])}" does not say whether it is a bug')
    return lines + _missing_lines(left, key)
