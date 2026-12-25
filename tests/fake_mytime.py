"""An in-memory MyTime (a Forge app behind Jira's GraphQL gateway) behind the Client transport.

FakeJira delegates the two MyTime paths to this class, so one client can talk to both.
"""
import json

from adria_bt.http import Client

CONSTANTS = {"cloudId": "cloud-1", "environmentId": "env-1", "appId": "app-1", "workspaceId": "ws-1",
             "moduleKey": "demomod", "managersGroup": "demo-managers"}
TOKEN_PATH = "/rest/internal/2/forge/context/token"
GRAPHQL_PATH = "/gateway/api/graphql"
EXTENSION = "ari:cloud:ecosystem::extension/app-1/env-1/static/demomod"
WORKSPACE = "ari:cloud:jira:cloud-1:workspace/ws-1"


class FakeMyTime:
    def __init__(self):
        self.calls = []        # (method, path, body)
        self.functions = {}    # function key -> response body
        self.invoked = []      # (function key, payload) of every call that reached the app

    def client(self, base="https://jira.test"):
        return Client(base, "me@test", "invented-api-token", transport=self._transport)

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
        key = payload["call"]["functionKey"]
        self.invoked.append((key, payload["call"]["payload"]))
        if key not in self.functions:
            return self._ok({"data": {"invokeExtension": {"success": False, "response": None,
                                                          "errors": [{"message": f"no function {key}"}]}}})
        return self._ok({"data": {"invokeExtension": {"success": True, "response": {"body": self.functions[key]}}}})

    @staticmethod
    def _ok(payload):
        return 200, json.dumps(payload).encode()
