"""Jira reads and the three guarded writes: create tickets, link blockers, move a ticket.

Every rule here is checked before anything is sent. A plan that breaks a rule is refused whole.
"""
import json
import re
import unicodedata
from urllib.parse import quote

from . import adf
from .config import MOVABLE_STAGES, PROJECT_KEY_RE, ConfigError
from .http import ApiError, UnusableAnswer

KEY_RE = re.compile(r"[A-Z][A-Z0-9]+-\d+")  # always used with fullmatch: `$` would let a trailing newline through
# The only requests the write path will send. There is no update and no delete.
ALLOWED_WRITES = (re.compile(r"/rest/api/3/issue"),
                  re.compile(r"/rest/api/3/issueLink"),
                  re.compile(r"/rest/api/3/issue/[A-Z][A-Z0-9]+-\d+/transitions"))  # matched with fullmatch
EPIC_LEVEL = 1
RECENT_TICKETS = 100   # how many of the user's latest tickets say where they are working
MOVABLE_LEVELS = (0, -1)   # a standard ticket, a sub-task
DONE_CATEGORY = "done"
SUMMARY_MAX = 255
REF_RE = re.compile(r"[\w.-]{1,40}")
PREFIX_MAX = 40   # a title prefix: what stands before the colon of a ticket's title
SPRINT_FIELD_SCHEMA = "com.pyxis.greenhopper.jira:gh-sprint"
# control, format, line and paragraph separator: what can break, erase or reorder a printed line
HIDDEN_CATEGORIES = ("Cc", "Cf", "Zl", "Zp")
# shown as nothing or as a blank though their category does not say so: variation selectors, fillers
UNSEEN_RE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
# what a status name may hold to be put in a command: inside double quotes, none of it means anything to Bash or to
# PowerShell, which also ends a string at a curly double quote
COMMAND_SAFE_RE = re.compile(r"[\w\u0300-\u034e\u0350-\u036f .,:;?/()\[\]&+#°'’–—-]+")
CREATABLE_KINDS = ("software", "business")   # the projectTypeKeys where a team creates its own tickets
KEYS_PER_SEARCH = 50
TICKET_FIELDS = ["summary", "project", "issuetype", "parent"]


class Refused(Exception):
    """A rule was broken; nothing was written."""

    def __init__(self, reasons):
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


class Partial(Exception):
    """A write failed after something had already been written. `written` lists what exists in Jira now."""

    def __init__(self, written, failure):
        self.written, self.failure = list(written), failure
        super().__init__(failure)


def describe(error):
    """One line saying what went wrong, for the report of a partial outcome."""
    if isinstance(error, Refused):
        return "; ".join(error.reasons)
    if isinstance(error, KeyboardInterrupt):
        return "interrupted"
    if isinstance(error, ApiError):
        return str(error)
    return f"{type(error).__name__}: {error}"


def visible(text):
    """One line of text others wrote, without what can break, erase or reorder it: each hidden character becomes a
    space, and one that shows nothing goes. For what is shown only, never for what is sent."""
    return "".join(" " if unicodedata.category(c) in HIDDEN_CATEGORIES else c for c in UNSEEN_RE.sub("", text or ""))


def printable(text):
    """A title from Jira, made safe to print on one line: `visible`, and runs of spaces collapse."""
    return re.sub(" {2,}", " ", visible(text))


def stage_command(project, stage, status):
    """The line that offers a status for a stage: the command that stores it, or none when its name, which others
    write, holds what a shell could run."""
    if not COMMAND_SAFE_RE.fullmatch(status):
        return f"no command for the status {printable(status)}: a shell could run what its name holds"
    return f'adria project setup {project} --set "stage.{stage}={status}"'


def project_of(key):
    """The project a ticket key belongs to."""
    return key.rsplit("-", 1)[0]


def block_links(fields):
    """(blocks this one, the issue at the other end) for each Blocks link of an issue's fields."""
    for link in fields.get("issuelinks") or []:
        if link["type"]["name"] == "Blocks":
            yield "inwardIssue" in link, link.get("inwardIssue") or link.get("outwardIssue")


def blocker_status(other, projects):
    """(status name, whether it is finished) of the issue a link names: short of the done stage of its project when one
    is stored, else outside the done category. (name, None) when the link does not say enough."""
    status = (other.get("fields") or {}).get("status") or {}
    name, category = status.get("name"), (status.get("statusCategory") or {}).get("key")
    done = ((projects.get(project_of(other["key"])) or {}).get("stages") or {}).get("done")
    if done:
        return name, name.lower() == done.lower() if name else None
    return name, category == DONE_CATEGORY if category else None


def open_blockers(fields, projects):
    """Keys of the blockers not finished yet, from the status each link carries. A link with no status says nothing."""
    return [other["key"] for blocking, other in block_links(fields)
            if blocking and blocker_status(other, projects)[1] is False]


def creation_refusal(key, mark, permitted, kind):
    """Why no ticket can be created in a project, None when one can. `mark` is the "create" of the project's file,
    `permitted` whether Jira gives this account CREATE_ISSUES there, `kind` its projectTypeKey. `allowed` lifts the
    default for a service desk, never a missing permission; any other mark than it refuses. No reason holds the command
    that lifts it: an agent reads them, and the choice is the user's."""
    lift = "only the user can lift this, in /adria-bt:setup"
    if mark not in (None, "allowed"):
        return f"project {key} is marked on this machine as one where no ticket is created; {lift}"
    if not permitted:
        return f"Jira gives this account no permission to create tickets in {key}"
    if mark == "allowed":
        return None
    if not (isinstance(kind, str) and kind):
        return f"cannot tell what kind of project {key} is, so no ticket is created there; {lift}"
    if kind not in CREATABLE_KINDS:
        what = "a service desk" if kind == "service_desk" else f"of the kind {printable(kind)}"
        return f"project {key} is {what}, where no ticket is created; {lift}"


def stage_of(status, category, cfg):
    """The stage a status stands for: the one the project's stored stages name, else `todo` or `under way` from its
    category, None when that says neither."""
    stages = (cfg or {}).get("stages") or {}
    for stage in ("todo", "doing", "review", "blocked"):
        named = stages.get(stage)
        if isinstance(named, str) and named.lower() == status.lower():
            return stage
    return {"new": "todo", "indeterminate": "under way"}.get(category)


def _prefix_problem(prefix):
    """Why this cannot be a title prefix, None when it can."""
    if not isinstance(prefix, str):
        return '"titlePrefix" must be a string'
    if any(unicodedata.category(c) in HIDDEN_CATEGORIES for c in prefix):
        return '"titlePrefix" must be one line of visible text'
    if not prefix.strip():
        return '"titlePrefix" is empty'
    if ":" in prefix:
        return '"titlePrefix" must not hold a colon; it is added for you'
    if len(prefix.strip()) > PREFIX_MAX:
        return f'"titlePrefix" is longer than {PREFIX_MAX} characters'


def check_plan_shape(plan):
    """Refuse a plan that is not shaped like one, with every reason, before anything reads from it. The project and the
    epic go into URLs, a search and a file name, so only keys get through."""
    if not isinstance(plan, dict):
        raise Refused("the plan must be a JSON object")
    if "module" in plan:
        raise Refused('the plan has "module", which no longer exists: name "project" (KEY), "epic" (KEY-1) and '
                      '"titlePrefix" in its place')
    errors = []
    project, epic = plan.get("project"), plan.get("epic")
    if not (isinstance(project, str) and PROJECT_KEY_RE.fullmatch(project)):
        errors.append('"project" must be a Jira project key like ABC')
    if not (isinstance(epic, str) and KEY_RE.fullmatch(epic)):
        errors.append('"epic" must be a ticket key like ABC-1')
    if problem := _prefix_problem(plan.get("titlePrefix")):
        errors.append(problem)
    tickets = plan.get("tickets")
    if tickets is not None and not isinstance(tickets, list):
        errors.append("tickets must be a list")
        tickets = []
    for i, t in enumerate(tickets or [], 1):
        if not isinstance(t, dict):
            errors.append(f"ticket {i} must be an object")
            continue
        for field in ("ref", "type", "summary", "description"):
            if t.get(field) is not None and not isinstance(t[field], str):
                errors.append(f"ticket {i}: {field} must be a string")
        if isinstance(t.get("ref"), str) and t["ref"] and not REF_RE.fullmatch(t["ref"]):   # it is printed in the dry run
            errors.append(f"ticket {i}: ref must be letters, digits, dots, hyphens and underscores, at most 40")
        blocked = t.get("blockedBy")
        if blocked is not None and not (isinstance(blocked, list) and all(isinstance(b, str) for b in blocked)):
            errors.append(f"ticket {i}: blockedBy must be a list of strings")
    if errors:
        raise Refused(errors)


class Jira:
    def __init__(self, client, dry_run=False, out=print):
        self.client, self.dry_run, self.out = client, dry_run, out
        self._me = None

    # ---------- transport ----------

    def _write(self, path, body):
        if not any(p.fullmatch(path) for p in ALLOWED_WRITES):
            raise Refused(f"write to {path} is not allowed")
        if self.dry_run:
            self.out(f"DRY-RUN POST {path} {json.dumps(body, ensure_ascii=False)}")
            return {}
        return self.client.request("POST", path, body)

    def _send(self, written, label, path, body, check=None):
        """One write. `written` collects what now exists in Jira, or may. Jira answering with a 4xx status means
        the request was not carried out; no answer, a 5xx, an unusable answer or an interruption means it may have been,
        and is listed as `sent, outcome unknown`. `check` raises when a 2xx answer cannot be used."""
        try:
            result = self._write(path, body)
            if check and not self.dry_run:
                check(result)
            return result
        except Refused:
            raise  # refused before anything was sent
        except (Exception, KeyboardInterrupt) as e:
            if not (isinstance(e, ApiError) and e.refused_by_server):
                written.append(f"sent, outcome unknown: {label}")
            raise

    # ---------- reads ----------

    def me(self):
        if self._me is None:
            self._me = self.client.request("GET", "/rest/api/3/myself")
        return self._me

    def issue(self, key, fields="summary,status,issuetype,assignee,parent,project,description,issuelinks"):
        return self.client.request("GET", f"/rest/api/3/issue/{key}?fields={fields}")

    def comments(self, key, latest=None):
        """-> (how many the ticket has, its latest ones or with `latest` None all of them), newest first."""
        found = []
        while True:
            size = 100 if latest is None else min(100, latest - len(found))
            page = self.client.request("GET", f"/rest/api/3/issue/{key}/comment?orderBy=-created"
                                              f"&startAt={len(found)}&maxResults={size}")
            values, total = page["comments"], page["total"]
            found += values
            if not values or len(found) >= total or (latest is not None and len(found) >= latest):
                return total, found[:latest]

    def search(self, jql, fields, limit=50):
        res = self.client.request("POST", "/rest/api/3/search/jql",
                                  {"jql": jql, "maxResults": limit, "fields": fields})
        return res.get("issues", [])

    def issue_type_levels(self, project_key):
        """{issue type name: hierarchy level}. 1 is an epic, 0 a standard ticket, -1 a sub-task."""
        types = self.client.request("GET", f"/rest/api/3/project/{project_key}").get("issueTypes", [])
        return {t["name"]: t.get("hierarchyLevel", 0) for t in types}

    def visible_type_levels(self, project_key):
        """issue_type_levels of a project tickets are about to be created in: Refused when the token cannot see it."""
        try:
            return self.issue_type_levels(project_key)
        except ApiError as e:
            if e.status in (403, 404):
                raise Refused(f"project {project_key}: no such project, or you cannot see it") from None
            raise

    # ---------- reads used by setup ----------

    def projects(self):
        """[{key, name}] of every project the account can see, by key."""
        found = {v["key"]: printable(v.get("name")).strip() or v["key"] for v in self._project_values()}
        return [{"key": k, "name": found[k]} for k in sorted(found)]

    def _project_values(self, query=""):
        start = 0
        while True:
            page = self.client.request("GET", f"/rest/api/3/project/search?startAt={start}&maxResults=50{query}")
            values = page.get("values", [])
            yield from values
            if page.get("isLast", True) or not values:
                return
            start += len(values)

    def creatable_projects(self):
        """{key: projectTypeKey} of the projects where Jira lets this account create tickets, in one search."""
        return {v["key"]: v.get("projectTypeKey") for v in self._project_values("&action=create")}

    def no_creation_reason(self, key, mark=None):
        """Why no ticket can be created in the project, None when one can. A permission that cannot be read, or an
        answer of another shape, is a reason: nothing is created on a guess."""
        if mark not in (None, "allowed"):
            return creation_refusal(key, mark, False, None)   # nothing to ask Jira
        unknown = f"cannot tell whether you may create tickets in {key}"
        try:
            answer = self.client.request("GET", f"/rest/api/3/mypermissions?projectKey={key}&permissions=CREATE_ISSUES")
            permitted = answer["permissions"]["CREATE_ISSUES"]["havePermission"]
        except UnusableAnswer:
            return f"{unknown}: Jira's answer could not be read"
        except ApiError as e:
            if e.status == 401:
                raise
            return f"{unknown}: " + (f"HTTP {e.status}" if e.status else "no answer from Jira")
        except (KeyError, TypeError):
            permitted = None
        if not isinstance(permitted, bool):
            return f"{unknown}: Jira's answer has an unexpected shape"
        kind = None
        if permitted and mark is None:
            try:
                kind = self.client.request("GET", f"/rest/api/3/project/{key}").get("projectTypeKey")
            except ApiError as e:
                if e.status == 401:
                    raise
            except AttributeError:
                pass
        return creation_refusal(key, mark, permitted, kind)

    def project_keys(self):
        return {p["key"] for p in self.projects()}

    def sprint_field_id(self):
        fields = self.client.request("GET", "/rest/api/3/field")
        return next((f["id"] for f in fields if (f.get("schema") or {}).get("custom") == SPRINT_FIELD_SCHEMA), None)

    def project_statuses(self, key):
        """[{name, category}] over the project's standard ticket types, in the order Jira lists them.
        category is new, indeterminate or done."""
        levels = self.issue_type_levels(key)
        per_type = self.client.request("GET", f"/rest/api/3/project/{key}/statuses")
        standard = [t for t in per_type if levels.get(t["name"]) == 0] or per_type
        found = {}
        for kind in standard:
            for s in kind.get("statuses", []):
                found.setdefault(s["name"], s["statusCategory"]["key"])
        return [{"name": n, "category": c} for n, c in found.items()]

    def groups_of(self, account_id):
        user = self.client.request("GET", f"/rest/api/3/user?accountId={quote(account_id)}&expand=groups")
        return [g["name"] for g in (user.get("groups") or {}).get("items", [])]

    def uses_sprints(self, key, sprint_field):
        """True when the project has an open sprint, or had tickets in one lately: between two sprints it still works
        in sprints, and a ticket created then must not silently stay out of them."""
        if not sprint_field:
            return False
        try:
            return bool(self.search(f"project = {key} AND (sprint in openSprints() OR "
                                    "(sprint is not EMPTY AND updated >= -90d))", [sprint_field], 1))
        except ApiError as e:
            if e.status == 400:  # the project has no sprint field in its JQL
                return False
            raise

    def recent_summaries(self, key, mine, limit=30):
        who = "assignee = currentUser() AND " if mine else ""
        issues = self.search(f"project = {key} AND {who}summary is not EMPTY ORDER BY created DESC", ["summary"], limit)
        return [i["fields"]["summary"] for i in issues]

    def my_tickets(self, fields, project=None, limit=RECENT_TICKETS):
        """The user's tickets, the most recently updated first, finished ones included."""
        scope = f"project = {project} AND " if project else ""
        return self.search(f"{scope}assignee = currentUser() ORDER BY updated DESC", fields, limit)

    def open_epics(self, key, limit=15):
        """[(key, summary)] of the project's epics that are not done."""
        names = [n for n, level in self.issue_type_levels(key).items() if level == EPIC_LEVEL]
        if not names:
            return []
        kinds = ", ".join(json.dumps(n) for n in names)
        issues = self.search(f"project = {key} AND issuetype in ({kinds}) AND statusCategory != Done "
                             "ORDER BY created DESC", ["summary"], limit)
        return [(i["key"], i["fields"]["summary"]) for i in issues]

    def tickets(self, keys, fields=TICKET_FIELDS):
        """[{key, fields}] for the keys that exist. A key list is one search per 50 keys; Jira fails the whole
        search when one key does not exist, so that batch is read key by key and the missing ones skipped."""
        found = []
        for i in range(0, len(keys), KEYS_PER_SEARCH):
            batch = keys[i:i + KEYS_PER_SEARCH]
            try:
                found.extend(self.search(f'key in ({", ".join(batch)})', fields, len(batch)))
            except ApiError as e:
                if e.status != 400:
                    raise
                for key in batch:
                    try:
                        found.append({"key": key, **self.issue(key, ",".join(fields))})
                    except ApiError as one:
                        if one.status not in (400, 404):
                            raise
        return found

    def _active_sprints(self, cfg):
        """{id: name} of the project's active sprints."""
        field = cfg["sprintField"]
        issues = self.search(f'project = {cfg["key"]} AND sprint in openSprints()', [field])
        try:
            return {s["id"]: s["name"] for i in issues for s in (i["fields"].get(field) or [])
                    if s.get("state") == "active"}
        except (AttributeError, KeyError, TypeError):
            raise UnusableAnswer("POST", "/rest/api/3/search/jql", 200, "the sprint data has an unexpected shape") from None

    def active_sprint(self, cfg):
        """-> (id, name) of the project's single active sprint, None when it does not use sprints."""
        if not cfg.get("sprintField"):
            return None
        active = self._active_sprints(cfg)
        if len(active) != 1:
            names = ", ".join(f"{printable(n)} ({i})" for i, n in active.items()) or "none"
            raise Refused(f'{cfg["key"]}: expected one active sprint, found {names}; '
                          'set "sprint" in the plan to a sprint id or "none"')
        return next(iter(active.items()))

    # ---------- create ----------

    def _epic(self, key):
        """-> (its key now, its fields) for the epic a plan names; Refused when there is none to read. Jira still answers
        to the former key of an issue that changed project, and the user approves the key they are shown."""
        try:
            found = self.issue(key, "summary,status,issuetype,project")
            return found["key"], found["fields"]
        except ApiError as e:
            if e.status in (403, 404):
                raise Refused(f"{key}: no such ticket, or you cannot see it") from None
            raise

    def create_tickets(self, cfg, plan, approve=None):
        """Create the plan's tickets under its epic, with its title prefix, then their Blocks links. `cfg` is the
        configuration of the plan's project.
        -> [(ref, key)] in creation order. Raises Refused before any write when a rule is broken, and Partial when
        a failure comes after a write was sent.

        Everything is resolved before the first write. `approve(requests, sprint, sprint_name)` is then given what will
        be sent and may raise Refused: `requests` is every body as it goes, except that the sprint's value reads
        "<sprint>" and, in a link, a ticket not created yet is "<its ref>"; `sprint` is the id or None."""
        check_plan_shape(plan)
        if plan["project"] != cfg["key"]:
            raise Refused(f'the plan is for {plan["project"]}, not {cfg["key"]}')
        errors = []
        epic_key, prefix, tickets = plan["epic"], plan["titlePrefix"].strip(), plan.get("tickets") or []
        if not tickets:
            raise Refused("the plan has no tickets")

        refs = [t.get("ref") for t in tickets]
        if len(set(refs)) != len(refs) or not all(refs):
            errors.append("every ticket needs a unique ref")
        levels = self.visible_type_levels(cfg["key"])
        if reason := self.no_creation_reason(cfg["key"], cfg.get("create")):
            raise Refused(reason)
        for t in tickets:
            where, kind, summary = f'ticket {t.get("ref")}', t.get("type"), (t.get("summary") or "").strip()
            if kind not in cfg["ticketTypes"]:
                errors.append(f'{where}: type {kind!r} is not one of {cfg["ticketTypes"]}')
            elif levels.get(kind) != 0:
                errors.append(f"{where}: type {kind!r} is an epic or sub-task in Jira; only standard tickets are created")
            if not summary:
                errors.append(f"{where}: summary is empty")
            elif re.match(re.escape(prefix) + r"(?![^\W_])", summary, re.IGNORECASE):  # not "Demo-Apps ..."
                errors.append(f"{where}: summary must not repeat the prefix {prefix!r}; it is added for you")
            elif any(unicodedata.category(c) in HIDDEN_CATEGORIES for c in summary):
                # a second line could pass for the `epic:` line the user approves
                errors.append(f"{where}: summary must be one line of visible text")
            elif len(f"{prefix}: {summary}") > SUMMARY_MAX:
                errors.append(f"{where}: title is longer than {SUMMARY_MAX} characters")
            if not (t.get("description") or "").strip():
                errors.append(f"{where}: description is empty")
            for blocker in t.get("blockedBy") or []:
                if blocker == t.get("ref"):
                    errors.append(f"{where}: blocks itself")
                elif blocker not in refs and not KEY_RE.fullmatch(blocker):
                    errors.append(f"{where}: blocker {blocker!r} is neither a ref in this plan nor an issue key")
        if errors:
            raise Refused(errors)

        order = self._dependency_order(tickets)
        epic_key, epic = self._epic(epic_key)
        if epic["issuetype"].get("hierarchyLevel") != EPIC_LEVEL:
            errors.append(f"{epic_key} is not an epic")
        if epic["project"]["key"] != cfg["key"]:
            errors.append(f'{epic_key} is in {epic["project"]["key"]}, not {cfg["key"]}')
        category = ((epic.get("status") or {}).get("statusCategory") or {}).get("key")
        if category is None:
            errors.append(f"{epic_key}: cannot tell whether it is finished; nothing is created under it")
        elif category == DONE_CATEGORY:
            errors.append(f"{epic_key} is in the done category")
        for key in sorted({b for t in tickets for b in t.get("blockedBy") or [] if b not in refs}):
            if self.issue(key, "issuetype")["fields"]["issuetype"].get("hierarchyLevel") == EPIC_LEVEL:
                errors.append(f"blocker {key} is an epic")
        if errors:
            raise Refused(errors)

        sprint, sprint_name = plan.get("sprint"), None
        if sprint is None:
            sprint = self.active_sprint(cfg)
            sprint, sprint_name = sprint if sprint else (None, None)
        elif sprint == "none":
            sprint = None
        elif not (cfg.get("sprintField") and isinstance(sprint, int) and not isinstance(sprint, bool)):
            raise Refused('"sprint" must be a sprint id or "none", in a project that uses sprints')
        else:
            try:  # the name is only for the person approving the plan; nothing in finding it may stop a pinned sprint
                sprint_name = self._active_sprints(cfg).get(sprint)
            except Exception:
                pass
        bodies = [self._issue_body(cfg, epic_key, prefix, t, sprint) for t in order]
        if approve:
            field = cfg.get("sprintField")
            requests = [[t["ref"], {k: "<sprint>" if k == field else v for k, v in body["fields"].items()}]
                        for t, body in zip(order, bodies)]
            unmade = {t["ref"]: f'<{t["ref"]}>' for t in order}
            requests += [self._link_body(blocker, ref, unmade) for blocker, ref in self._links(order)]
            approve(requests, sprint, sprint_name)
        self.out(f'epic: {epic_key} {printable(epic.get("summary"))}')
        self.out("sprint: none" if sprint is None else
                 f"sprint: {printable(sprint_name)} ({sprint})" if sprint_name else f"sprint: {sprint}")

        created, keys, written = [], {}, []
        try:
            self._write_tickets(order, bodies, created, keys, written)
        except (Exception, KeyboardInterrupt) as e:
            if written:
                raise Partial(written, describe(e)) from e
            raise
        return created

    def _issue_body(self, cfg, epic_key, prefix, ticket, sprint):
        fields = {"project": {"key": cfg["key"]}, "issuetype": {"name": ticket["type"]},
                  "summary": f'{prefix}: {ticket["summary"].strip()}',
                  "description": adf.from_markdown(ticket["description"]),
                  "parent": {"key": epic_key},
                  "assignee": {"accountId": self.me()["accountId"]}}
        if sprint is not None:
            fields[cfg["sprintField"]] = sprint
        return {"fields": fields}

    @staticmethod
    def _links(order):
        """(blocker, ref of the blocked ticket) for every link of the plan, in the order they are sent."""
        return [(blocker, t["ref"]) for t in order for blocker in t.get("blockedBy") or []]

    @staticmethod
    def _link_body(blocker, ref, keys):
        # Blocks: the blocker is the inward issue, the blocked ticket the outward one.
        return {"type": {"name": "Blocks"}, "inwardIssue": {"key": keys.get(blocker, blocker)},
                "outwardIssue": {"key": keys[ref]}}

    def _write_tickets(self, order, bodies, created, keys, written):
        """The writes of create_tickets. `written` collects a line for everything that may now exist in Jira."""
        def usable_key(result):
            if not (isinstance(result, dict) and isinstance(result.get("key"), str) and KEY_RE.fullmatch(result["key"])):
                raise UnusableAnswer("POST", "/rest/api/3/issue", 200, "the answer holds no ticket key")

        for t, body in zip(order, bodies):
            fields = body["fields"]
            result = self._send(written, fields["summary"], "/rest/api/3/issue", body, usable_key)
            key = result.get("key") or f'<{t["ref"]}>'
            keys[t["ref"]] = key
            created.append((t["ref"], key))
            if not self.dry_run:
                written.append(f'{key}: {fields["summary"]}')
            self.out(f'{"would create" if self.dry_run else "created"} {key}: {fields["summary"]}')

        for blocker, ref in self._links(order):
            label = f'link: {keys.get(blocker, blocker)} blocks {keys[ref]}'
            self._send(written, label, "/rest/api/3/issueLink", self._link_body(blocker, ref, keys))
            written.append(label)
        if not self.dry_run:
            self._check_links(order, keys)

    @staticmethod
    def _dependency_order(tickets):
        """Blockers first. Refuses a cycle."""
        by_ref, done, order = {t["ref"]: t for t in tickets}, set(), []
        while len(order) < len(tickets):
            ready = [t for t in tickets if t["ref"] not in done
                     and all(b in done or b not in by_ref for b in t.get("blockedBy") or [])]
            if not ready:
                raise Refused("the blockedBy links form a cycle")
            for t in ready:
                done.add(t["ref"])
                order.append(t)
        return order

    def _check_links(self, tickets, keys):
        for t in tickets:
            wanted = {keys.get(b, b) for b in t.get("blockedBy") or []}
            if not wanted:
                continue
            links = self.issue(keys[t["ref"]], "issuelinks")["fields"].get("issuelinks", [])
            found = {l["inwardIssue"]["key"] for l in links if l["type"]["name"] == "Blocks" and "inwardIssue" in l}
            if wanted - found:
                raise Refused(f'{keys[t["ref"]]} was created but is not shown as blocked by '
                              f'{sorted(wanted - found)}; check the links in Jira')

    # ---------- move ----------

    @staticmethod
    def check_movable(stage):
        if stage not in MOVABLE_STAGES:
            raise Refused(f"only {' and '.join(MOVABLE_STAGES)} are allowed; "
                          f"{stage!r} stays with the user or the team lead")

    def _ask_stage(self, project, key, stage, stages, status):
        """The move needs a stage nobody has decided: ConfigError with one command for each status this ticket can
        go to, outside the done category, and one for "never". Refused when there is none. The status it is in now is
        offered too when it can be the stage: Jira leaves it out of the transitions. Those of other stages are not, and
        those under way come first. Reads only."""
        transitions = self.client.request("GET", f"/rest/api/3/issue/{key}/transitions")["transitions"]
        used, names = {s.lower() for s in stages.values() if s}, {}
        for to in [t["to"] for t in transitions]:
            category = (to.get("statusCategory") or {}).get("key")
            if category and category != DONE_CATEGORY and to["name"].lower() not in used:
                names[to["name"]] = category
        now = status["name"]
        if transitions and (status.get("statusCategory") or {}).get("key") == "indeterminate" and now.lower() not in used:
            names = {now: "indeterminate", **names}
        if not names:
            raise Refused(f"Jira offers you no status change on {key} that could be {stage}")
        offered = sorted(names, key=lambda name: names[name] != "indeterminate")
        lines = [f"project {project} has no status chosen for {stage}, and nothing was moved. Ask which one it is, "
                 "then run:"]
        lines += [f"  {stage_command(project, stage, name)}" for name in [*offered, "none"]]
        raise ConfigError("\n".join(lines))

    def move(self, cfg, key, stage):
        """Move one of the user's own tickets to the doing or review stage. -> the new status name, or None when it is
        already there: it says so and sends nothing. A stage that is not decided is asked about, once the ticket is
        known to be one that could be moved."""
        self.check_movable(stage)
        stages = cfg.get("stages") or {}
        f = self.issue(key, "status,issuetype,assignee,project")["fields"]
        errors = []
        if f["project"]["key"] != cfg["key"]:
            errors.append(f'{key} is not in {cfg["key"]}')
        level = f["issuetype"].get("hierarchyLevel")
        if level == EPIC_LEVEL:
            errors.append(f"{key} is an epic; epics are never moved")
        elif level not in MOVABLE_LEVELS:
            what = "has no hierarchy level in Jira" if level is None else f"is at hierarchy level {level!r}"
            errors.append(f"{key} {what}; only standard tickets and sub-tasks are moved")
        if (f.get("assignee") or {}).get("accountId") != self.me()["accountId"]:
            errors.append(f"{key} is not assigned to you")
        if errors:
            raise Refused(errors)
        if stage in stages and stages[stage] is None:
            raise Refused(f'tickets of {cfg["key"]} are never moved to {stage}, as you chose; change it with: '
                          f'adria project setup {cfg["key"]} --set "stage.{stage}=<status>"')
        target = stages.get(stage)
        if not target:
            self._ask_stage(cfg["key"], key, stage, stages, f["status"])
        if f["status"]["name"].lower() == target.lower():
            self.out(f"{key} is already in {printable(target)}")
            return None
        transitions = self.client.request("GET", f"/rest/api/3/issue/{key}/transitions")["transitions"]
        match = next((t for t in transitions if t["to"]["name"].lower() == target.lower()), None)
        if match is None:
            raise Refused(f'{key}: no transition to {target!r} from {f["status"]["name"]!r}')
        # Whatever the project file says, nothing is ever moved into the done category.
        category = (match["to"].get("statusCategory") or {}).get("key")
        if category is None:
            raise Refused(f"{key}: cannot tell the category of status {target!r}; refusing to move it")
        if category == DONE_CATEGORY:
            raise Refused(f"{key}: {target!r} is in the done category; nothing is moved to done")
        written = []
        try:
            self._send(written, f"transition to {printable(target)} for {key}", f"/rest/api/3/issue/{key}/transitions",
                       {"transition": {"id": match["id"]}})
        except (Exception, KeyboardInterrupt) as e:
            if written:
                raise Partial(written, describe(e)) from e
            raise
        if self.dry_run:
            return target
        written.append(f"transition to {printable(target)} sent for {key}")
        try:
            now = self.issue(key, "status")["fields"]["status"]["name"]
            if now.lower() != target.lower():
                raise Refused(f"{key} is in {now!r} after the move, expected {target!r}")
        except (Exception, KeyboardInterrupt) as e:
            raise Partial(written, describe(e)) from e
        return now
