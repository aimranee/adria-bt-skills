"""An in-memory MyTime (a Forge app behind Jira's GraphQL gateway) behind the Client transport.

FakeJira delegates the two MyTime paths to this class, so one client can talk to both.

Every resolver the CLI uses has an answer built from the state below. `functions` overrides an answer,
`fail` makes one call of one function go wrong, `invoked` records every function key that reached the app.
"""
import datetime as dt
import json
import re

from adria_bt.http import Client

CONSTANTS = {"cloudId": "cloud-1", "environmentId": "env-1", "appId": "app-1", "workspaceId": "ws-1",
             "moduleKey": "demomod", "managersGroup": "demo-managers"}
TOKEN_PATH = "/rest/internal/2/forge/context/token"
GRAPHQL_PATH = "/gateway/api/graphql"
EXTENSION = "ari:cloud:ecosystem::extension/app-1/env-1/static/demomod"
WORKSPACE = "ari:cloud:jira:cloud-1:workspace/ws-1"
TIMEOUT = {"message": "Invocation timed out", "extensions": {"errorType": "FUNCTION_TIME_OUT", "statusCode": 500}}


def _date(pattern, text):
    """Parse a date written the way one resolver wants it, and fail the test when it is written any other way."""
    m = re.fullmatch(pattern, text)
    assert m, f"date {text!r} does not look like {pattern}"
    return dt.date(int(m["y"]), int(m["m"]), int(m["d"]))


PADDED = r"(?P<m>\d\d)/(?P<d>\d\d)/(?P<y>\d{4})"
SLASH = r"(?P<m>[1-9]\d?)/(?P<d>[1-9]\d?)/(?P<y>\d{4})"
DASH = r"(?P<m>[1-9]\d?)-(?P<d>[1-9]\d?)-(?P<y>\d{4})"


class FakeMyTime:
    def __init__(self):
        self.calls = []        # (method, path, body)
        self.functions = {}    # function key -> response body, instead of the answer built from the state
        self.invoked = []      # (function key, payload) of every call that reached the app
        self.entries = []      # imputations, as the app returns them
        self.phases = {"DEMO": [{"idPhase": 11, "nomPhase": "Development", "closed": False}]}
        self.default_phases = {}                 # issue key -> phase name; else "Development"
        self.approvals = {}                      # (project key, "M-D-YYYY") -> approval
        self.teams_by_project = {"DEMO": [{"nom": "Team A", "responsable": "acc-lead",
                                           "membres": ["acc-me"], "projects": ["DEMO"]}]}
        self.users = {"acc-lead": "Lead One", "acc-lead-2": "Lead Two"}
        self.failures = {}                       # (function key, call number) -> how
        self.ranges_time_out = False             # every read of more than one day of entries times out

    def client(self, base="https://jira.test"):
        return Client(base, "me@test", "invented-api-token", transport=self._transport)

    def add(self, day, issue, hours, kind="NORMAL", description="work", status="Draft"):
        self.entries.append({"spentTimeDate": day, "issueKey": issue, "timeSpentInHours": hours, "type": kind,
                             "description": description, "status": status})

    def fail(self, function_key, how, on=1):
        """The `on`-th call of this function goes wrong: timeout, error, rejected, http500, http400, no-answer, empty."""
        self.failures[(function_key, on)] = how

    @property
    def keys(self):
        return [k for k, _ in self.invoked]

    @property
    def writes(self):
        return [(k, p) for k, p in self.invoked if k.startswith("Save")]

    def _transport(self, method, url, headers, data):
        path = url.replace("https://jira.test", "")
        result = self.handle(method, path, json.loads(data) if data else None)
        assert result is not None, f"not a MyTime path: {path}"
        return result

    def handle(self, method, path, body):
        """-> (status, raw) for the MyTime paths, None for any other path."""
        if path not in (TOKEN_PATH, GRAPHQL_PATH):
            return None
        self.calls.append((method, path, body))
        assert method == "POST", f"unexpected {method} {path}"
        if path == TOKEN_PATH:
            assert body["extension"]["id"] == EXTENSION, body["extension"]["id"]
            return self._ok({"token": "context-token"})
        call = body["variables"]["input"]
        assert call["extensionId"] == EXTENSION and call["contextIds"] == [WORKSPACE]
        payload = call["payload"]
        assert payload["contextToken"] == "context-token"
        assert payload["context"]["cloudId"] == "cloud-1" and payload["context"]["moduleKey"] == "demomod"
        key, sent = payload["call"]["functionKey"], payload["call"]["payload"]
        self.invoked.append((key, sent))
        how = self.failures.get((key, self.keys.count(key)))
        if how:
            return self._failed(how)
        if key == "getUserImputationsGroupedBy" and self.ranges_time_out and sent["startDate"] != sent["endDate"]:
            return self._failed("timeout")
        if key in self.functions:
            return self._answer(self.functions[key])
        resolver = getattr(self, f"_fn_{key}", None)
        if resolver is None:
            return self._invocation_failed([{"message": f"no function {key}"}])
        return self._answer(resolver(sent))

    def _failed(self, how):
        if how == "timeout":
            return self._invocation_failed([TIMEOUT])
        if how == "error":
            return self._invocation_failed([{"message": "boom", "extensions": {"errorType": "UNHANDLED"}}])
        if how == "rejected":
            return self._answer({"error": True, "message": "ERR-IMP-ADD: cannot add"})
        if how == "http500":
            return 500, b'{"message": "gateway boom"}'
        if how == "http400":
            return 400, b'{"message": "bad request"}'
        if how == "redirect":
            return 302, b""
        if how == "empty":
            return self._answer(None)
        if how == "no-answer":
            raise OSError("timed out")
        raise AssertionError(f"unknown failure {how}")

    def _answer(self, body):
        return self._ok({"data": {"invokeExtension": {"success": True, "response": {"body": body}}}})

    def _invocation_failed(self, errors):
        return self._ok({"data": {"invokeExtension": {"success": False, "response": None, "errors": errors}}})

    # ---------- resolvers ----------

    def _between(self, start, end):
        return [e for e in self.entries if start <= dt.date.fromisoformat(e["spentTimeDate"]) <= end]

    def _fn_getUserImputationsGroupedBy(self, p):
        assert p["userId"] is None and p["groupBy"] == "issue" and p["viewBy"] == "Days"
        grouped = {}
        for e in self._between(_date(PADDED, p["startDate"]), _date(PADDED, p["endDate"])):
            grouped.setdefault(e["issueKey"], {"Data": {"imputations": []}})["Data"]["imputations"].append(dict(e))
        return {"ResponseData": grouped}

    def _fn_getUSerImputationsByprojectAndDates(self, p):
        rows = self._between(_date(SLASH, p["startDate"]), _date(SLASH, p["endDate"]))
        return [dict(e) for e in rows if e["issueKey"].split("-")[0] == p["projectKey"]]

    def _fn_getPhasesOptions(self, p):
        return self.phases.get(p["projectKey"], [])

    def _fn_getPhaseDefaultValue(self, p):
        return self.default_phases.get(p["issueKey"], "Development")

    def _fn_getApprobationForPeriodAndProject(self, p):
        _date(DASH, p["period"])
        assert p["accountId"]
        return self.approvals.get((p["projectKey"], p["period"]),
                                  {"status": 500, "message": "Approbation not found for this period"})

    def _fn_getUserTeamsByProject(self, p):
        assert p["accountId"]
        return self.teams_by_project.get(p["projectKey"], [])

    def _fn_getReviewerUserInfo(self, p):
        if p["userId"] not in self.users:
            return {}  # seen live for a value that is not an account id
        return {"accountId": p["userId"], "displayName": self.users[p["userId"]]}

    def _fn_SaveImputation(self, p):
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", p["spentTimeDate"]), p["spentTimeDate"]
        self.add(p["spentTimeDate"], p["issue"]["key"], p["timeSpentInHours"], p["type"]["value"], p["description"])
        return {"id": len(self.entries), **self.entries[-1]}

    def _fn_SaveApprobation(self, p):
        _date(SLASH, p["period"])
        approval = {"id": len(self.approvals) + 1, "status": p["status"], "reviewerId": p["reviewer"]["id"],
                    "ownerId": p["accountId"], "comment": None}
        self.approvals[(p["projectKey"], p["period"].replace("/", "-"))] = approval
        return approval

    @staticmethod
    def _ok(payload):
        return 200, json.dumps(payload).encode()
