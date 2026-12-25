"""JSON over HTTPS with Basic auth. The transport is injectable so tests never touch the network."""
import base64
import http.client
import json
import urllib.error
import urllib.request


class ApiError(Exception):
    """A call that did not give a usable answer. `status` is the HTTP status; 0 means no answer at all
    (timeout, refused connection). A 4xx status is Jira saying no. A 5xx status says something broke on the way,
    which does not tell whether the request was carried out."""

    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path} -> HTTP {status}: {body[:300]}" if status
                         else f"{method} {path} -> no answer: {body[:300]}")
        self.status = status

    @property
    def refused_by_server(self):
        """True when the server answered with a 4xx status, so the request was not carried out."""
        return 400 <= self.status < 500


class UnusableAnswer(ApiError):
    """A 2xx answer whose body is not JSON: the request may well have been carried out."""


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
        except (OSError, http.client.HTTPException) as e:  # DNS failure, refused connection, timeout, cut answer
            raise ApiError(method, path, 0, str(e))
        if status >= 400:
            raise ApiError(method, path, status, raw.decode("utf-8", "replace"))
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise UnusableAnswer(method, path, status, "the answer is not JSON: " + raw.decode("utf-8", "replace")) from None
