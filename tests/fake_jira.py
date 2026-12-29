"""An in-memory Jira behind the Client transport. Records every request; fails on any method but GET/POST."""
import json
import re
from urllib.parse import parse_qs, urlparse

from adria_bt.http import Client

from .fake_mytime import GRAPHQL_PATH, TOKEN_PATH, FakeMyTime

ME = "acc-me"
# `modules` is what an earlier version stored: nothing reads it, and files that hold it keep working
PROJECT = {"key": "DEMO", "language": "en",
           "stages": {"todo": "To Do", "doing": "In Progress", "review": "Validation", "done": "Done"},
           "ticketTypes": ["Story", "Bug"], "sprintField": "customfield_1",
           "modules": {"Demo-App": {"titlePrefix": "Demo-App", "epic": "DEMO-1",
                                    "repos": ["bitbucket.org/acme/demo-backend", "bitbucket.org/acme/demo-frontend"]}}}


def _issue(kind="Story", level=0, status="To Do", assignee=ME, project="DEMO", sprints=None,
           summary=None, parent=None):
    return {"fields": {"issuetype": {"name": kind, "hierarchyLevel": level}, "status": {"name": status},
                       "assignee": {"accountId": assignee} if assignee else None,
                       "project": {"key": project}, "issuelinks": [], "customfield_1": sprints,
                       "summary": summary, "parent": parent}}


def _status(name, category):
    return {"name": name, "statusCategory": {"key": category}}


WORKFLOW = [_status("To Do", "new"), _status("In Progress", "indeterminate"),
            _status("Validation", "indeterminate"), _status("Done", "done")]


class FakeJira:
    def __init__(self):
        self.calls = []       # (method, path, body)
        self.past_sprints = False   # tickets were in a sprint lately, though none may be open now
        self.sprints = [{"id": 7, "name": "Sprint 7", "state": "active"}]
        self.issues = {"DEMO-1": _issue("Epic", 1, summary="Demo-App epic"), "DEMO-5": _issue(),
                       "DEMO-6": _issue(assignee="acc-other")}
        self.next_id = 100
        # what the setup reads
        self.mytime = FakeMyTime()
        self.projects = ["DEMO", "OTHER"]
        self.names = {}       # {project key: its name}; a key without one is named after itself
        self.project_page = 50
        self.project_types = {}    # {project key: projectTypeKey}; a key without one is a software project
        self.cannot_create = set()  # projects where this account has no CREATE_ISSUES permission
        self.comments = {}         # {ticket key: [comment as Jira returns it]}, oldest first
        self.comment_page = 100    # the most comments one answer holds
        self.transitions = {"11": "To Do", "21": "In Progress", "31": "Done", "41": "Validation"}
        self.fields = [{"id": "summary", "schema": {"type": "string"}},
                       {"id": "customfield_1", "name": "Sprint",
                        "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}]
        self.workflow = list(WORKFLOW)
        self.groups = {ME: ["demo-devs"]}
        self.my_titles, self.project_titles = [], []
        self.sprint_search_fails = False
        self.email = None   # Jira can leave the address out
        self.reject_token = False
        self.fail_status = 400        # the status the two hooks below answer with: 4xx not carried out, 5xx unknown
        self.creates_allowed = None   # None: any number of creates succeed; N: the (N+1)th fails with fail_status
        self.links_fail = False       # every link POST fails with fail_status
        self.links_dropped = False    # link POSTs answer 201 but Jira does not keep the link
        self.intercept = None         # f(method, path, body) -> None (carry on), (status, bytes), or raises (e.g. OSError)
        self.keep_transitions = False  # a transition answers 204 but the status does not change

    def add_ticket(self, key, summary, parent=None, project="DEMO", kind="Story", level=0, status="To Do",
                   assignee=ME):
        self.issues[key] = _issue(kind, level, summary=summary, parent=parent, project=project, status=status,
                                  assignee=assignee)

    @property
    def writes(self):
        reads = ("/rest/api/3/search/jql", TOKEN_PATH, GRAPHQL_PATH)  # POSTs that only read
        return [(m, p, b) for m, p, b in self.calls if m != "GET" and p not in reads]

    def client(self):
        return Client("https://jira.test", "me@test", "invented-api-token", transport=self._transport)

    def _transport(self, method, url, headers, data):
        path = url.replace("https://jira.test", "")
        body = json.loads(data) if data else None
        mytime = self.mytime.handle(method, path, body)
        if mytime is not None:
            self.calls.append((method, path, body))
            return mytime
        self.calls.append((method, path, body))
        assert method in ("GET", "POST"), f"unexpected {method} {path}"
        if self.intercept is not None:
            answer = self.intercept(method, path, body)
            if answer is not None:
                return answer
        bare = path.split("?")[0]
        query = parse_qs(urlparse(path).query)
        if bare == "/rest/api/3/myself":
            if self.reject_token:
                return 401, b'{"message": "Unauthorized"}'
            return self._ok({"accountId": ME, "displayName": "Me", **({"emailAddress": self.email} if self.email else {})})
        m = re.fullmatch(r"/rest/api/3/project/([A-Z]+)", bare)
        if m and m.group(1) in self.projects:
            return self._ok({"projectTypeKey": self.project_types.get(m.group(1), "software"), "issueTypes": [{"name": "Story", "hierarchyLevel": 0}, {"name": "Bug", "hierarchyLevel": 0},
                                            {"name": "Epic", "hierarchyLevel": 1}, {"name": "Sub-task", "hierarchyLevel": -1}]})
        if bare == "/rest/api/3/mypermissions":
            key = query["projectKey"][0]
            assert query.get("permissions") == ["CREATE_ISSUES"], path
            if key not in self.projects:
                return 404, b'{"errorMessages": ["no project"]}'
            return self._ok({"permissions": {"CREATE_ISSUES": {"key": "CREATE_ISSUES",
                                                               "havePermission": key not in self.cannot_create}}})
        if bare == "/rest/api/3/search/jql":
            return self._search(body["jql"], body.get("maxResults", 50), body.get("fields", []))
        if bare == "/rest/api/3/field":
            return self._ok(self.fields)
        if bare == "/rest/api/3/project/search":
            start, size = int(query.get("startAt", ["0"])[0]), min(self.project_page, int(query.get("maxResults", ["50"])[0]))
            found = [k for k in self.projects
                     if query.get("action") != ["create"] or k not in self.cannot_create]
            return self._ok({"values": [{"key": k, "name": self.names.get(k, f"{k} project"),
                                         "projectTypeKey": self.project_types.get(k, "software")}
                                        for k in found[start:start + size]],
                             "isLast": start + size >= len(found)})
        if bare == "/rest/api/3/user":
            who = query["accountId"][0]
            assert query.get("expand") == ["groups"], path
            return self._ok({"accountId": who, "groups": {"items": [{"name": n} for n in self.groups.get(who, [])]}})
        m = re.fullmatch(r"/rest/api/3/project/([A-Z]+)/statuses", bare)
        if m and m.group(1) in self.projects:
            return self._ok([{"name": kind, "statuses": self.workflow} for kind in ("Story", "Bug", "Epic")])
        if bare == "/rest/api/3/issue" and method == "POST":
            made = self.next_id - 100
            if self.creates_allowed is not None and made >= self.creates_allowed:
                return self.fail_status, b'{"errorMessages": ["boom"]}'
            key = f"DEMO-{self.next_id}"
            self.next_id += 1
            self.issues[key] = _issue(body["fields"]["issuetype"]["name"])
            return self._ok({"key": key})
        if bare == "/rest/api/3/issueLink" and method == "POST":
            if self.links_fail:
                return self.fail_status, b'{"errorMessages": ["link boom"]}'
            if self.links_dropped:
                return 201, b""
            blocked = self.issues[body["outwardIssue"]["key"]]
            blocked["fields"]["issuelinks"].append({"type": {"name": "Blocks"}, "inwardIssue": body["inwardIssue"]})
            return 201, b""
        m = re.fullmatch(r"/rest/api/3/issue/([A-Z]+-\d+)/comment", bare)
        if m and m.group(1) in self.issues and method == "GET":
            assert query.get("orderBy") == ["-created"], path
            start, size = int(query["startAt"][0]), min(self.comment_page, int(query["maxResults"][0]))
            newest = self.comments.get(m.group(1), [])[::-1]
            return self._ok({"startAt": start, "total": len(newest), "comments": newest[start:start + size]})
        m = re.fullmatch(r"/rest/api/3/issue/([A-Z]+-\d+)(/transitions)?", bare)
        if m and m.group(1) in self.issues:
            issue = self.issues[m.group(1)]
            if not m.group(2):
                return self._ok(self._shown(m.group(1)))
            targets = self.transitions
            if method == "GET":
                return self._ok({"transitions": [{"id": i, "to": {"name": n,
                                                                  "statusCategory": {"key": self._category(n)}}}
                                                 for i, n in targets.items()]})
            if not self.keep_transitions:
                issue["fields"]["status"]["name"] = targets[body["transition"]["id"]]
            return 204, b""
        return 404, b'{"errorMessages": ["not found"]}'

    def _shown(self, key):
        f = dict(self.issues[key]["fields"])
        status = f["status"]["name"]
        f["status"] = {"name": status, "statusCategory": {"key": self._category(status)}}
        parent = f.get("parent")
        if parent:
            p = self.issues[parent]["fields"]
            f["parent"] = {"key": parent, "fields": {"summary": p["summary"], "issuetype": p["issuetype"]}}
        project = f["project"]["key"]
        f["project"] = {"projectTypeKey": self.project_types.get(project, "software"), **f["project"]}
        f["issuelinks"] = [self._linked(link) for link in f.get("issuelinks", [])]
        return {"key": key, "fields": f}

    def _linked(self, link):
        """A link as Jira returns it: the issue at the other end comes with its status and the status's category."""
        link = dict(link)
        for end in ("inwardIssue", "outwardIssue"):
            if end in link and link[end]["key"] in self.issues:
                status = self.issues[link[end]["key"]]["fields"]["status"]["name"]
                link[end] = {**link[end], "fields": {"status": {"name": status,
                                                                "statusCategory": {"key": self._category(status)}}}}
        return link

    def _category(self, status):
        return next((s["statusCategory"]["key"] for s in self.workflow if s["name"] == status), None)

    def _search(self, jql, limit, fields):
        terms = re.findall(r'summary ~ "([^"]*)\*"', jql)
        if terms:  # as the real one: a wildcard term starts a word and is accent-sensitive; only the fields asked for
            found = [self._shown(k) for k, v in self.issues.items()
                     if any(re.search(r"\b" + re.escape(t), (v["fields"]["summary"] or "").lower()) for t in terms)
                     and not ("statusCategory != Done" in jql
                              and self._category(v["fields"]["status"]["name"]) == "done")]
            return self._ok({"issues": [{"key": i["key"], "fields": {n: i["fields"].get(n) for n in fields}}
                                        for i in found[:limit]]})
        if "statusCategory != Done ORDER BY updated" in jql:   # ticket mine
            scope = re.match(r"project = (\S+) AND ", jql)
            mine = [k for k, v in self.issues.items()
                    if (v["fields"]["assignee"] or {}).get("accountId") == ME
                    and self._category(v["fields"]["status"]["name"]) != "done"
                    and (not scope or k.startswith(f"{scope.group(1)}-"))]
            return self._ok({"issues": [self._shown(k) for k in mine[:limit]]})
        if "assignee = currentUser() ORDER BY updated" in jql:   # my recent tickets, finished ones included
            scope = re.match(r"project = (\S+) AND ", jql)
            mine = [k for k, v in self.issues.items() if (v["fields"]["assignee"] or {}).get("accountId") == ME
                    and (not scope or v["fields"]["project"]["key"] == scope.group(1))]
            return self._ok({"issues": [self._shown(k) for k in mine[:limit]]})
        keys = re.search(r"key in \(([^)]*)\)", jql)
        if keys:
            wanted = [k.strip() for k in keys.group(1).split(",")]
            missing = [k for k in wanted if k not in self.issues]
            if missing:  # the real Jira fails the whole query on one unknown key
                return 400, json.dumps({"errorMessages": [f"An issue with key '{missing[0]}' does not exist"]}).encode()
            return self._ok({"issues": [self._shown(k) for k in wanted]})
        if "openSprints()" in jql:
            if self.sprint_search_fails:
                return 400, b'{"errorMessages": ["no sprint field"]}'
            if "sprint is not EMPTY AND updated >= -90d" in jql and self.past_sprints:
                return self._ok({"issues": [{"key": "DEMO-5", "fields": {"customfield_1": self.sprints}}]})
            issues = [{"key": "DEMO-5", "fields": {"customfield_1": self.sprints}}] if self.sprints else []
            return self._ok({"issues": issues})
        if "issuetype in (" in jql:
            scope = re.match(r"project = (\S+) AND ", jql).group(1)
            found = [{"key": k, "fields": {"summary": v["fields"]["summary"]}} for k, v in self.issues.items()
                     if v["fields"]["issuetype"]["hierarchyLevel"] == 1 and v["fields"]["project"]["key"] == scope
                     and self._category(v["fields"]["status"]["name"]) != "done"]
            return self._ok({"issues": found[:limit]})
        if "ORDER BY created" in jql:
            titles = self.my_titles if "currentUser()" in jql else self.project_titles
            return self._ok({"issues": [{"key": f"DEMO-{i}", "fields": {"summary": t}} for i, t in enumerate(titles)][:limit]})
        raise AssertionError(f"fake has no answer for {jql}")

    @staticmethod
    def _ok(payload):
        return 200, json.dumps(payload).encode()
