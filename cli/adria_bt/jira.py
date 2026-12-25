"""Jira reads and the three guarded writes: create tickets, link blockers, move a ticket.

Every rule here is checked before anything is sent. A plan that breaks a rule is refused whole.
"""
import json
import re
from urllib.parse import quote

from . import adf
from .http import ApiError

KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
MOVABLE_STAGES = ("doing", "review")
# The only requests the write path will send. There is no update and no delete.
ALLOWED_WRITES = (re.compile(r"^/rest/api/3/issue$"),
                  re.compile(r"^/rest/api/3/issueLink$"),
                  re.compile(r"^/rest/api/3/issue/[A-Z][A-Z0-9]+-\d+/transitions$"))
EPIC_LEVEL = 1
DONE_CATEGORY = "done"
SUMMARY_MAX = 255
SPRINT_FIELD_SCHEMA = "com.pyxis.greenhopper.jira:gh-sprint"
KEYS_PER_SEARCH = 50
TICKET_FIELDS = ["summary", "project", "issuetype", "parent"]


class Refused(Exception):
    """A rule was broken; nothing was written."""

    def __init__(self, reasons):
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


class Jira:
    def __init__(self, client, dry_run=False, out=print):
        self.client, self.dry_run, self.out = client, dry_run, out
        self._me = None

    # ---------- transport ----------

    def _write(self, path, body):
        if not any(p.match(path) for p in ALLOWED_WRITES):
            raise Refused(f"write to {path} is not allowed")
        if self.dry_run:
            self.out(f"DRY-RUN POST {path} {json.dumps(body, ensure_ascii=False)}")
            return {}
        return self.client.request("POST", path, body)

    # ---------- reads ----------

    def me(self):
        if self._me is None:
            self._me = self.client.request("GET", "/rest/api/3/myself")
        return self._me

    def issue(self, key, fields="summary,status,issuetype,assignee,parent,project,description,issuelinks"):
        return self.client.request("GET", f"/rest/api/3/issue/{key}?fields={fields}")

    def search(self, jql, fields, limit=50):
        res = self.client.request("POST", "/rest/api/3/search/jql",
                                  {"jql": jql, "maxResults": limit, "fields": fields})
        return res.get("issues", [])

    def issue_type_levels(self, project_key):
        """{issue type name: hierarchy level}. 1 is an epic, 0 a standard ticket, -1 a sub-task."""
        types = self.client.request("GET", f"/rest/api/3/project/{project_key}").get("issueTypes", [])
        return {t["name"]: t.get("hierarchyLevel", 0) for t in types}

    # ---------- reads used by setup ----------

    def project_keys(self):
        """The keys of every project the account can see."""
        found, start = set(), 0
        while True:
            page = self.client.request("GET", f"/rest/api/3/project/search?startAt={start}&maxResults=50")
            values = page.get("values", [])
            found.update(v["key"] for v in values)
            if page.get("isLast", True) or not values:
                return found
            start += len(values)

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
        """True when the project has open sprints right now."""
        if not sprint_field:
            return False
        try:
            return bool(self.search(f"project = {key} AND sprint in openSprints()", [sprint_field], 1))
        except ApiError as e:
            if e.status == 400:  # the project has no sprint field in its JQL
                return False
            raise

    def recent_summaries(self, key, mine, limit=30):
        who = "assignee = currentUser() AND " if mine else ""
        issues = self.search(f"project = {key} AND {who}summary is not EMPTY ORDER BY created DESC", ["summary"], limit)
        return [i["fields"]["summary"] for i in issues]

    def open_epics(self, key, limit=15):
        """[(key, summary)] of the project's epics that are not done."""
        names = [n for n, level in self.issue_type_levels(key).items() if level == EPIC_LEVEL]
        if not names:
            return []
        kinds = ", ".join(json.dumps(n) for n in names)
        issues = self.search(f"project = {key} AND issuetype in ({kinds}) AND statusCategory != Done "
                             "ORDER BY created DESC", ["summary"], limit)
        return [(i["key"], i["fields"]["summary"]) for i in issues]

    def tickets(self, keys):
        """[{key, fields}] for the keys that exist. A key list is one search per 50 keys; Jira fails the whole
        search when one key does not exist, so that batch is read key by key and the missing ones skipped."""
        found = []
        for i in range(0, len(keys), KEYS_PER_SEARCH):
            batch = keys[i:i + KEYS_PER_SEARCH]
            try:
                found.extend(self.search(f'key in ({", ".join(batch)})', TICKET_FIELDS, len(batch)))
            except ApiError as e:
                if e.status != 400:
                    raise
                for key in batch:
                    try:
                        found.append({"key": key, **self.issue(key, ",".join(TICKET_FIELDS))})
                    except ApiError as one:
                        if one.status not in (400, 404):
                            raise
        return found

    def active_sprint(self, cfg):
        """-> (id, name) of the project's single active sprint, None when it does not use sprints."""
        field = cfg.get("sprintField")
        if not field:
            return None
        issues = self.search(f'project = {cfg["key"]} AND sprint in openSprints()', [field])
        active = {s["id"]: s["name"] for i in issues for s in (i["fields"].get(field) or [])
                  if s.get("state") == "active"}
        if len(active) != 1:
            names = ", ".join(f"{n} ({i})" for i, n in active.items()) or "none"
            raise Refused(f'{cfg["key"]}: expected one active sprint, found {names}; '
                          'set "sprint" in the plan to a sprint id or "none"')
        return next(iter(active.items()))

    # ---------- create ----------

    def create_tickets(self, cfg, plan):
        """Create the plan's tickets under the module's epic, then their Blocks links.
        -> [(ref, key)] in creation order. Raises Refused before any write when a rule is broken."""
        errors = []
        module = (cfg.get("modules") or {}).get(plan.get("module"))
        if module is None:
            raise Refused(f'module {plan.get("module")!r} is not configured in {cfg["key"]}')
        prefix, tickets = module["titlePrefix"], plan.get("tickets") or []
        if not tickets:
            raise Refused("the plan has no tickets")

        refs = [t.get("ref") for t in tickets]
        if len(set(refs)) != len(refs) or not all(refs):
            errors.append("every ticket needs a unique ref")
        levels = self.issue_type_levels(cfg["key"])
        for t in tickets:
            where, kind, summary = f'ticket {t.get("ref")}', t.get("type"), (t.get("summary") or "").strip()
            if kind not in cfg["ticketTypes"]:
                errors.append(f'{where}: type {kind!r} is not one of {cfg["ticketTypes"]}')
            elif levels.get(kind) != 0:
                errors.append(f"{where}: type {kind!r} is an epic or sub-task in Jira; only standard tickets are created")
            if not summary:
                errors.append(f"{where}: summary is empty")
            elif summary.lower().startswith(prefix.lower()):
                errors.append(f"{where}: summary must not repeat the prefix {prefix!r}; it is added for you")
            elif len(f"{prefix}: {summary}") > SUMMARY_MAX:
                errors.append(f"{where}: title is longer than {SUMMARY_MAX} characters")
            if not (t.get("description") or "").strip():
                errors.append(f"{where}: description is empty")
            for blocker in t.get("blockedBy") or []:
                if blocker == t.get("ref"):
                    errors.append(f"{where}: blocks itself")
                elif blocker not in refs and not KEY_RE.match(blocker):
                    errors.append(f"{where}: blocker {blocker!r} is neither a ref in this plan nor an issue key")
        if errors:
            raise Refused(errors)

        order = self._dependency_order(tickets)
        epic = self.issue(module["epic"], "issuetype,project")["fields"]
        if epic["issuetype"].get("hierarchyLevel") != EPIC_LEVEL or epic["project"]["key"] != cfg["key"]:
            errors.append(f'{module["epic"]} is not an epic of {cfg["key"]}')
        for key in sorted({b for t in tickets for b in t.get("blockedBy") or [] if b not in refs}):
            if self.issue(key, "issuetype")["fields"]["issuetype"].get("hierarchyLevel") == EPIC_LEVEL:
                errors.append(f"blocker {key} is an epic")
        if errors:
            raise Refused(errors)

        sprint = plan.get("sprint")
        if sprint is None:
            sprint = self.active_sprint(cfg)
            sprint = sprint[0] if sprint else None
        elif sprint == "none":
            sprint = None
        elif not (cfg.get("sprintField") and isinstance(sprint, int)):
            raise Refused('"sprint" must be a sprint id or "none", in a project that uses sprints')

        created, keys = [], {}
        for t in order:
            fields = {"project": {"key": cfg["key"]}, "issuetype": {"name": t["type"]},
                      "summary": f'{prefix}: {t["summary"].strip()}',
                      "description": adf.from_markdown(t["description"]),
                      "parent": {"key": module["epic"]},
                      "assignee": {"accountId": self.me()["accountId"]}}
            if sprint is not None:
                fields[cfg["sprintField"]] = sprint
            key = self._write("/rest/api/3/issue", {"fields": fields}).get("key") or f'<{t["ref"]}>'
            keys[t["ref"]] = key
            created.append((t["ref"], key))
            self.out(f'{"would create" if self.dry_run else "created"} {key}: {fields["summary"]}')

        for t in order:
            for blocker in t.get("blockedBy") or []:
                # Blocks: the blocker is the inward issue, the blocked ticket the outward one.
                self._write("/rest/api/3/issueLink", {"type": {"name": "Blocks"},
                                                      "inwardIssue": {"key": keys.get(blocker, blocker)},
                                                      "outwardIssue": {"key": keys[t["ref"]]}})
        if not self.dry_run:
            self._check_links(order, keys)
        return created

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

    def move(self, cfg, key, stage):
        """Move one of the user's own tickets to the doing or review stage. -> the new status name."""
        if stage not in MOVABLE_STAGES:
            raise Refused(f"only {' and '.join(MOVABLE_STAGES)} are allowed; "
                          f"{stage!r} stays with the user or the team lead")
        target = cfg["stages"][stage]
        f = self.issue(key, "status,issuetype,assignee,project")["fields"]
        errors = []
        if f["project"]["key"] != cfg["key"]:
            errors.append(f'{key} is not in {cfg["key"]}')
        if f["issuetype"].get("hierarchyLevel") == EPIC_LEVEL:
            errors.append(f"{key} is an epic; epics are never moved")
        if (f.get("assignee") or {}).get("accountId") != self.me()["accountId"]:
            errors.append(f"{key} is not assigned to you")
        if errors:
            raise Refused(errors)
        if f["status"]["name"].lower() == target.lower():
            self.out(f"{key} is already in {target}")
            return target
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
        self._write(f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": match["id"]}})
        if self.dry_run:
            return target
        now = self.issue(key, "status")["fields"]["status"]["name"]
        if now.lower() != target.lower():
            raise Refused(f"{key} is in {now!r} after the move, expected {target!r}")
        return now
