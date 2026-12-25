"""JSON over HTTPS with Basic auth. The transport is injectable so tests never touch the network.

The credential goes to the site and nowhere else: no redirect is followed, and it is removed from every answer."""
import base64
import http.client
import json
import urllib.error
import urllib.parse
import urllib.request


class ApiError(Exception):
    """A call that did not give a usable answer. `status` is the HTTP status; 0 means no answer at all
    (timeout, refused connection). A 4xx status is Jira saying no. A 3xx (a redirect, never followed) or 5xx status
    does not tell whether the request was carried out."""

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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the Authorization header wherever a redirect points, plain http included. Handling none of
    them leaves each as an HTTPError."""

    def http_error_302(self, *args):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _urllib_transport(method, url, headers, data):
    """-> (status, body), and for an error status the Location header (or None) as a third item."""
    req = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=40) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read(), e.headers.get("Location")


def _redacted(raw, secrets):
    for secret in filter(None, secrets):
        raw = raw.replace(secret.encode(), b"<redacted>")
    return raw


def _redirect(location):
    """What to say of a redirect. Only the target's host is named: the rest of the address can hold a token."""
    try:
        host = urllib.parse.urlsplit(location or "").hostname
    except ValueError:
        host = None
    return f"the server answered with a redirect{f' to {host}' if host else ''}; it was not followed"


class Client:
    def __init__(self, base_url, email, token, transport=None):
        self.base = base_url.rstrip("/")
        self.email = email
        encoded = base64.b64encode(f"{email}:{token}".encode()).decode()
        self._authorization = f"Basic {encoded}"
        self._credential = (self._authorization, encoded, token)
        self._transport = transport or _urllib_transport

    def request(self, method, path, body=None, secrets=(), quote=True):
        """The credential sent and every one of `secrets` are removed from the answer before anything reads it, so
        neither the result nor an error can show one. quote=False quotes none of the answer in an error, for one that
        is itself a secret."""
        def said(raw):
            return raw.decode("utf-8", "replace") if quote else "the answer was not understood"

        hidden = (*self._credential, *secrets)
        headers = {"Authorization": self._authorization, "Accept": "application/json",
                   "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        try:
            status, raw, *location = self._transport(method, self.base + path, headers, data)
        except (OSError, http.client.HTTPException) as e:  # DNS failure, refused connection, timeout, cut answer
            raise ApiError(method, path, 0, _redacted(str(e).encode(errors="replace"), hidden).decode())
        raw = _redacted(raw, hidden)
        if 300 <= status < 400:
            target = location[0] if location else None
            raise ApiError(method, path, status,
                           _redirect(target and _redacted(target.encode(errors="replace"), hidden).decode()))
        if status >= 400:
            raise ApiError(method, path, status, said(raw))
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise UnusableAnswer(method, path, status,
                                 ("the answer is not JSON: " if quote else "") + said(raw)) from None
