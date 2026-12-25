"""JSON over HTTPS with Basic auth. The transport is injectable so tests never touch the network."""
import base64
import json
import urllib.error
import urllib.request


class ApiError(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path} -> HTTP {status}: {body[:300]}")
        self.status = status


def _urllib_transport(method, url, headers, data):
    req = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Client:
    def __init__(self, base_url, email, token, transport=None):
        self.base = base_url.rstrip("/")
        self._auth = base64.b64encode(f"{email}:{token}".encode()).decode()
        self._transport = transport or _urllib_transport

    def request(self, method, path, body=None):
        headers = {"Authorization": f"Basic {self._auth}", "Accept": "application/json",
                   "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        try:
            status, raw = self._transport(method, self.base + path, headers, data)
        except OSError as e:  # DNS failure, refused connection, timeout
            raise ApiError(method, path, 0, str(e))
        if status >= 400:
            raise ApiError(method, path, status, raw.decode("utf-8", "replace"))
        return json.loads(raw) if raw else {}
