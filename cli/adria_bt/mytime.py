"""MyTime reads and the two guarded writes: log one entry, submit one project's week.

MyTime is a Forge app inside Jira. Its backend is reached through Jira's own gateway with the Jira
credentials: a context token, then a GraphQL `invokeExtension` call per function. Both endpoints are
internal and undocumented, so a failure here is reported and never fatal to the caller's other work.

A read and a write are the same HTTP POST, so the function key is the only guard: `call` refuses, before
sending anything, any key that is not in READ_FUNCTIONS, and `write` any key that is not in
WRITE_FUNCTIONS. A new function is added to one of the two lists, with a test. Every site constant
(ids, module key, managers group) is in config/site.json.

The response shapes come from one user's working calls. An answer that does not have the expected shape
is an error, never an empty result: an unread week must not look like an empty one.
"""
import datetime as dt
import json
import re
import unicodedata

from .http import ApiError
from .jira import HIDDEN_CATEGORIES, Refused

TOKEN_PATH = "/rest/internal/2/forge/context/token"
GRAPHQL_PATH = "/gateway/api/graphql"
APP_VERSION = "18.30.0"  # must be a version string; its value is not checked by MyTime
TIMEOUT_TYPE = "FUNCTION_TIME_OUT"
NOT_SUBMITTED = "Approbation not found"
MUTATION = """mutation invoke($input: InvokeExtensionInput!) {
  invokeExtension(input: $input) { success response { body } errors { message extensions { errorType statusCode } } } }"""


class MyTimeError(Exception):
    timed_out = False  # the app's function ran out of time


class NotSaved(MyTimeError):
    """MyTime answered a write by saying no: it was not carried out."""


# ---------- the three date formats of the resolvers ----------

def date_padded(day):
    """MM/DD/YYYY: the read of the week's entries."""
    return f"{day.month:02d}/{day.day:02d}/{day.year}"


def date_dashes(day):
    """M-D-YYYY: the period of an approval read."""
    return f"{day.month}-{day.day}-{day.year}"


def date_slashes(day):
    """M/D/YYYY: the reads and the write of a submission."""
    return f"{day.month}/{day.day}/{day.year}"


def _entry(raw):
    """One imputation in the CLI's own shape."""
    day, key, hours = raw["spentTimeDate"], raw["issueKey"], raw["timeSpentInHours"]
    if not (isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and isinstance(key, str) and key
            and isinstance(hours, (int, float)) and not isinstance(hours, bool)):
        raise ValueError(day, key, hours)
    kind = raw.get("type")
    return {"date": day, "ticket": key, "hours": int(hours) if hours == int(hours) else hours,
            "type": (kind.get("value") if isinstance(kind, dict) else kind) or "",
            "description": raw.get("description") or "", "status": raw.get("status") or ""}


class MyTime:
    READ_FUNCTIONS = frozenset({
        "getTeams", "getUserImputationsGroupedBy", "getPhasesOptions", "getPhaseDefaultValue",
        "getApprobationForPeriodAndProject", "getUserTeamsByProject", "getReviewerUserInfo",
        "getUSerImputationsByprojectAndDates",  # the capital S is the app's
    })
    WRITE_FUNCTIONS = frozenset({"SaveImputation", "SaveApprobation"})

    def __init__(self, client, constants, dry_run=False, out=print):
        self.client, self.managers_group = client, constants["managersGroup"]
        self.dry_run, self.out = dry_run, out
        self._cloud, self._env = constants["cloudId"], constants["environmentId"]
        self._module = constants["moduleKey"]
        self._extension = f'ari:cloud:ecosystem::extension/{constants["appId"]}/{self._env}/static/{self._module}'
        self._workspace = f'ari:cloud:jira:{self._cloud}:workspace/{constants["workspaceId"]}'
        self._token = None

    # ---------- transport ----------

    def _context_token(self):
        if self._token is None:
            extension = {"id": self._extension, "key": self._module, "environmentId": self._env,
                         "environmentType": "PRODUCTION", "appVersion": APP_VERSION,
                         "type": "jira:globalPage", "properties": {}}
            reply = self.client.request("POST", TOKEN_PATH, {
                "extension": extension, "extensionData": {"type": "jira:globalPage"},
                "localId": self._extension, "useWorkspaceAri": True}, quote=False)
            self._token = (reply.get("token") if isinstance(reply, dict) else None) or ""
            if not self._token:
                raise MyTimeError("MyTime gave no context token")
        return self._token

    def _invoke(self, function_key, payload):
        """Send one function call, read or write. Only `call` and `write` come here, after their own checks."""
        token = self._context_token()
        variables = {"input": {
            "contextIds": [self._workspace], "extensionId": self._extension, "entryPoint": "resolver",
            "payload": {"call": {"functionKey": function_key, "payload": payload},
                        "context": {"cloudId": self._cloud, "localId": self._extension,
                                    "environmentId": self._env, "environmentType": "PRODUCTION",
                                    "moduleKey": self._module, "siteUrl": self.client.base,
                                    "extension": {"type": "jira:globalPage"}},
                        "contextToken": token}}}
        # the token is taken out of the whole answer: what the app says is quoted in errors and printed
        body = self.client.request("POST", GRAPHQL_PATH, {"query": MUTATION, "variables": variables},
                                   secrets=(token,))
        if body.get("errors"):
            raise self._error(function_key, body["errors"])
        invoked = body["data"]["invokeExtension"]
        if not invoked["success"]:
            raise self._error(function_key, invoked.get("errors"))
        return (invoked.get("response") or {}).get("body")

    @staticmethod
    def _error(function_key, errors):
        error = MyTimeError(f"{function_key}: {str(errors)[:300]}")
        # read from the structured errors: the text above is cut
        error.timed_out = any(isinstance(e, dict) and (e.get("extensions") or {}).get("errorType") == TIMEOUT_TYPE
                              for e in errors or [])
        return error

    @staticmethod
    def _guard(function_key, allowed, what):
        if not isinstance(function_key, str) or function_key not in allowed:
            raise Refused(f"MyTime function {function_key!r} refused: allowed {what} are {', '.join(sorted(allowed))}")

    def call(self, function_key, payload):
        """Invoke one read function of the app. -> its response body."""
        self._guard(function_key, self.READ_FUNCTIONS, "reads")
        return self._invoke(function_key, payload)

    def write(self, function_key, payload):
        """Invoke one of the two writes. -> the app's answer, None on a dry run.
        NotSaved, or an ApiError with a 4xx status: not carried out. Any other exception: it may have been."""
        self._guard(function_key, self.WRITE_FUNCTIONS, "writes")
        if self.dry_run:
            # a Jira title in it must not break or reorder the line; a JSON escape keeps the request shown exact
            shown = "".join(json.dumps(c)[1:-1] if unicodedata.category(c) in HIDDEN_CATEGORIES else c
                            for c in json.dumps(payload, ensure_ascii=False))
            self.out(f"DRY-RUN {function_key} contextToken=<redacted> {shown}")
            return None
        body = self._invoke(function_key, payload)
        if isinstance(body, dict) and (body.get("error") or str(body.get("message", "")).startswith("ERR-")):
            why = str(body.get("message") or body.get("error"))[:300]
            raise NotSaved(f"{function_key}: MyTime refused it: {why}"
                           + (" (the week is locked)" if why.startswith("ERR-IMP-ADD") else ""))
        status = body.get("status") if isinstance(body, dict) else None
        if not isinstance(body, dict) or (isinstance(status, int) and status >= 400):
            raise MyTimeError(f"{function_key}: unexpected answer {str(body)[:300]}")
        return body

    # ---------- reads ----------

    def teams(self):
        """[{teamId, nom, responsable (account id), membres [account ids], projects [keys]}] for every team."""
        return self.call("getTeams", {}) or []

    def entries(self, start, end):
        """The user's entries from start to end, in date order. A range that runs into the app's 25 s limit is
        read again one day at a time, and a single day that does is read once more (reads only)."""
        try:
            return self._entries(start, end)
        except MyTimeError as e:
            if not e.timed_out:
                raise
        if start == end:
            return self._entries(start, end)
        days = (start + dt.timedelta(days=i) for i in range((end - start).days + 1))
        return [entry for day in days for entry in self.entries(day, day)]

    def _entries(self, start, end):
        body = self.call("getUserImputationsGroupedBy", {
            "userId": None, "startDate": date_padded(start), "endDate": date_padded(end),
            "groupBy": "issue", "exportToCsv": False, "viewBy": "Days",
            "reportFilter": {"userIds": [], "projectKeys": [], "issueKeys": [], "teamIds": [], "impTypes": []}})
        try:
            grouped = body["ResponseData"]
            groups = grouped.values() if grouped else []
            found = [_entry(raw) for group in groups for raw in group["Data"]["imputations"]]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise MyTimeError(f"getUserImputationsGroupedBy: unexpected answer {str(body)[:300]}") from None
        wanted = [e for e in found if start.isoformat() <= e["date"] <= end.isoformat()]
        return sorted(wanted, key=lambda e: (e["date"], e["ticket"]))

    def phases(self, project):
        """The project's budget lines: [{idPhase, nomPhase, closed}]."""
        body = self.call("getPhasesOptions", {"projectKey": project})
        if not (isinstance(body, list) and all(
                isinstance(p, dict) and {"idPhase", "nomPhase"} <= p.keys() and isinstance(p.get("closed"), bool)
                for p in body)):
            raise MyTimeError(f"getPhasesOptions: unexpected answer {str(body)[:300]}")
        return body

    def default_phase(self, issue_key):
        """The name of the ticket's default budget line, None when it has none."""
        body = self.call("getPhaseDefaultValue", {"issueKey": issue_key})
        if body == {}:   # what a service-desk ticket answers
            return None
        if body is not None and not isinstance(body, str):
            raise MyTimeError(f"getPhaseDefaultValue: unexpected answer {str(body)[:300]}")
        return body or None

    def teams_of(self, account_id, project):
        """The user's teams on a project: [{nom, responsable (account id), membres, projects}]."""
        body = self.call("getUserTeamsByProject", {"accountId": account_id, "projectKey": project})
        if not (isinstance(body, list) and all(isinstance(t, dict) for t in body)):
            raise MyTimeError(f"getUserTeamsByProject: unexpected answer {str(body)[:300]}")
        return body

    def reviewer(self, user_id):
        """{accountId, displayName} of the person a week is submitted to, None when the app knows no account
        for that value (it answers {})."""
        body = self.call("getReviewerUserInfo", {"userId": user_id})
        if body == {}:
            return None
        if not (isinstance(body, dict) and body.get("accountId") == user_id and body.get("displayName")):
            raise MyTimeError(f"getReviewerUserInfo: unexpected answer {str(body)[:300]}")
        return body

    def project_imputations(self, account_id, project, start, end):
        """The project's entries of those days, exactly as the app returns them: a submission sends them back."""
        body = self.call("getUSerImputationsByprojectAndDates", {
            "accountId": account_id, "projectKey": project,
            "startDate": date_slashes(start), "endDate": date_slashes(end)})
        if not (isinstance(body, list) and all(
                isinstance(row, dict) and isinstance(row.get("timeSpentInHours"), (int, float)) for row in body)):
            raise MyTimeError(f"getUSerImputationsByprojectAndDates: unexpected answer {str(body)[:300]}")
        return body

    def approval(self, project, monday, account_id):
        """The status of the project's approval for that week, None when the week is not submitted."""
        found = self._approval(project, monday, account_id)
        return found and found["status"]

    def submitted_to(self, project, monday, account_id):
        """-> (submitted, who received that week as MyTime records it: an account id, or anything else)."""
        found = self._approval(project, monday, account_id)
        return bool(found), found and found.get("reviewerId")

    def _approval(self, project, monday, account_id):
        """The project's approval for that week, None when there is none. Only the app's known "not found" answer
        means that: anything else unexpected is refused."""
        body = self.call("getApprobationForPeriodAndProject",
                         {"projectKey": project, "period": date_dashes(monday), "accountId": account_id})
        if isinstance(body, dict):
            status = body.get("status")
            if status == 500 and str(body.get("message", "")).startswith(NOT_SUBMITTED):
                return None
            if isinstance(status, str) and status:
                return body
        raise Refused(f"{project}: unexpected answer from the approval read: {str(body)[:200]}")
