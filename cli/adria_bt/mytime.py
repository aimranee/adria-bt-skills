"""A read-only MyTime client.

MyTime is a Forge app inside Jira. Its backend is reached through Jira's own gateway with the Jira
credentials: a context token, then a GraphQL `invokeExtension` call per function. Both endpoints are
internal and undocumented, so a failure here is reported and never fatal to the caller's other work.

Read-only by construction: `call` refuses, before sending anything, any function key that is not in
READ_FUNCTIONS, an explicit list of the reads the CLI uses. A new read is added there, with a test. Every site constant (ids, module key, managers group) is in config/site.json.
"""
from .jira import Refused

TOKEN_PATH = "/rest/internal/2/forge/context/token"
GRAPHQL_PATH = "/gateway/api/graphql"
APP_VERSION = "18.30.0"  # must be a version string; its value is not checked by MyTime
MUTATION = """mutation invoke($input: InvokeExtensionInput!) {
  invokeExtension(input: $input) { success response { body } errors { message extensions { errorType statusCode } } } }"""


class MyTimeError(Exception):
    pass


class MyTime:
    READ_FUNCTIONS = frozenset({"getTeams"})

    def __init__(self, client, constants):
        self.client, self.managers_group = client, constants["managersGroup"]
        self._cloud, self._env = constants["cloudId"], constants["environmentId"]
        self._module = constants["moduleKey"]
        self._extension = f'ari:cloud:ecosystem::extension/{constants["appId"]}/{self._env}/static/{self._module}'
        self._workspace = f'ari:cloud:jira:{self._cloud}:workspace/{constants["workspaceId"]}'
        self._token = None

    def _context_token(self):
        if self._token is None:
            extension = {"id": self._extension, "key": self._module, "environmentId": self._env,
                         "environmentType": "PRODUCTION", "appVersion": APP_VERSION,
                         "type": "jira:globalPage", "properties": {}}
            reply = self.client.request("POST", TOKEN_PATH, {
                "extension": extension, "extensionData": {"type": "jira:globalPage"},
                "localId": self._extension, "useWorkspaceAri": True})
            self._token = reply.get("token") or ""
            if not self._token:
                raise MyTimeError("MyTime gave no context token")
        return self._token

    def call(self, function_key, payload):
        """Invoke one read function of the app. -> its response body."""
        if not isinstance(function_key, str) or function_key not in self.READ_FUNCTIONS:
            raise Refused(f"MyTime function {function_key!r} refused: allowed reads are "
                          f"{', '.join(sorted(self.READ_FUNCTIONS))}")
        variables = {"input": {
            "contextIds": [self._workspace], "extensionId": self._extension, "entryPoint": "resolver",
            "payload": {"call": {"functionKey": function_key, "payload": payload},
                        "context": {"cloudId": self._cloud, "localId": self._extension,
                                    "environmentId": self._env, "environmentType": "PRODUCTION",
                                    "moduleKey": self._module, "siteUrl": self.client.base,
                                    "extension": {"type": "jira:globalPage"}},
                        "contextToken": self._context_token()}}}
        body = self.client.request("POST", GRAPHQL_PATH, {"query": MUTATION, "variables": variables})
        if body.get("errors"):
            raise MyTimeError(f"{function_key}: {str(body['errors'])[:300]}")
        invoked = body["data"]["invokeExtension"]
        if not invoked["success"]:
            raise MyTimeError(f"{function_key}: {str(invoked.get('errors'))[:300]}")
        return (invoked.get("response") or {}).get("body")

    def teams(self):
        """[{teamId, nom, responsable (account id), membres [account ids], projects [keys]}] for every team."""
        return self.call("getTeams", {}) or []
