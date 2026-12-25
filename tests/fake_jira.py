"""An in-memory Jira behind the Client transport. Records every request; fails on any method but GET/POST."""
import json
import re

from adria_bt.http import Client

ME = "acc-me"
PROJECT = {"key": "DEMO", "language": "en",
           "stages": {"todo": "To Do", "doing": "In Progress", "review": "Validation", "done": "Done"},
           "ticketTypes": ["Story", "Bug"], "sprintField": "customfield_1",
           "modules": {"Demo-App": {"titlePrefix": "Demo-App", "epic": "DEMO-1",
                                    "repos": ["bitbucket.org/acme/demo-backend", "bitbucket.org/acme/demo-frontend"]}}}


def _issue(kind="Story", level=0, status="To Do", assignee=ME, project="DEMO", sprints=None):
    return {"fields": {"issuetype": {"name": kind, "hierarchyLevel": level}, "status": {"name": status},
                       "assignee": {"accountId": assignee} if assignee else None,
                       "project": {"key": project}, "issuelinks": [], "customfield_1": sprints}}


class FakeJira:
    def __init__(self):
        self.calls = []       # (method, path, body)
        self.sprints = [{"id": 7, "name": "Sprint 7", "state": "active"}]
        self.issues = {"DEMO-1": _issue("Epic", 1), "DEMO-5": _issue(), "DEMO-6": _issue(assignee="acc-other")}
        self.next_id = 100

    @property
    def writes(self):
        return [(m, p, b) for m, p, b in self.calls if m != "GET" and p != "/rest/api/3/search/jql"]

    def client(self):
        return Client("https://jira.test", "me@test", "token", transport=self._transport)

    def _transport(self, method, url, headers, data):
        path = url.replace("https://jira.test", "")
        body = json.loads(data) if data else None
        self.calls.append((method, path, body))
        assert method in ("GET", "POST"), f"unexpected {method} {path}"
        bare = path.split("?")[0]
        if bare == "/rest/api/3/myself":
            return self._ok({"accountId": ME, "displayName": "Me"})
        if bare == "/rest/api/3/project/DEMO":
            return self._ok({"issueTypes": [{"name": "Story", "hierarchyLevel": 0}, {"name": "Bug", "hierarchyLevel": 0},
                                            {"name": "Epic", "hierarchyLevel": 1}, {"name": "Sub-task", "hierarchyLevel": -1}]})
        if bare == "/rest/api/3/search/jql":
            return self._ok({"issues": [{"key": "DEMO-5", "fields": {"customfield_1": self.sprints}}]})
        if bare == "/rest/api/3/issue" and method == "POST":
            key = f"DEMO-{self.next_id}"
            self.next_id += 1
            self.issues[key] = _issue(body["fields"]["issuetype"]["name"])
            return self._ok({"key": key})
        if bare == "/rest/api/3/issueLink" and method == "POST":
            blocked = self.issues[body["outwardIssue"]["key"]]
            blocked["fields"]["issuelinks"].append({"type": {"name": "Blocks"}, "inwardIssue": body["inwardIssue"]})
            return 201, b""
        m = re.fullmatch(r"/rest/api/3/issue/([A-Z]+-\d+)(/transitions)?", bare)
        if m and m.group(1) in self.issues:
            issue = self.issues[m.group(1)]
            if not m.group(2):
                return self._ok(issue)
            targets = {"11": "To Do", "21": "In Progress", "31": "Done", "41": "Validation"}
            if method == "GET":
                return self._ok({"transitions": [{"id": i, "to": {"name": n}} for i, n in targets.items()]})
            issue["fields"]["status"]["name"] = targets[body["transition"]["id"]]
            return 204, b""
        return 404, b'{"errorMessages": ["not found"]}'

    @staticmethod
    def _ok(payload):
        return 200, json.dumps(payload).encode()
