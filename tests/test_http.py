"""The transport: the credential it sends is never shown again, and never sent anywhere else."""
import base64
import email.message
import io
import json
import unittest
import urllib.request
import urllib.response
from unittest import mock

from adria_bt.http import ApiError, Client, UnusableAnswer

TOKEN = "invented-api-token"
BASE64 = base64.b64encode(f"me@test:{TOKEN}".encode()).decode()
SECRETS = (TOKEN, BASE64)


class NoCredentialEcho(unittest.TestCase):
    """A proxy or gateway page can repeat the request headers. The base64 part decodes to the token."""

    def client(self, status, body_of):
        def transport(method, url, headers, data):
            return status, body_of(headers["Authorization"])
        return Client("https://jira.test", "me@test", TOKEN, transport=transport)

    @staticmethod
    def echo(sent):
        return f"<pre>Authorization: {sent}\n{sent.split()[1]}\n{TOKEN}</pre>"

    def assert_clean(self, text, context=None):
        for secret in SECRETS:
            self.assertNotIn(secret, text, context)

    def test_an_error_text_never_holds_the_credential(self):
        for status in (200, 401, 500, 502):  # 200: not JSON, so it is quoted too
            for method in ("GET", "POST"):
                with self.assertRaises(ApiError) as ctx:
                    self.client(status, lambda sent: self.echo(sent).encode()).request(method, "/x")
                self.assert_clean(str(ctx.exception), status)
                self.assertIn("<redacted>", str(ctx.exception), status)

    def test_a_successful_answer_never_holds_the_credential(self):
        answer = self.client(200, lambda sent: json.dumps(
            {"header": sent, "part": sent.split()[1], "token": TOKEN, "kept": "Basic auth"}).encode()
        ).request("GET", "/x")
        self.assertEqual(answer, {"header": "<redacted>", "part": "<redacted>", "token": "<redacted>",
                                  "kept": "Basic auth"})

    def test_an_empty_token_or_secret_leaves_the_answer_as_it_is(self):
        client = Client("https://jira.test", "me@test", "", transport=lambda *request: (200, b'{"key": "DEMO-1"}'))
        self.assertEqual(client.request("GET", "/x", secrets=("", None)), {"key": "DEMO-1"})

    def test_a_failure_with_no_answer_does_not_quote_the_credential(self):
        def broken(method, url, headers, data):
            raise OSError(f"bad status line: {headers['Authorization']}")
        with self.assertRaises(ApiError) as ctx:
            Client("https://jira.test", "me@test", TOKEN, transport=broken).request("GET", "/x")
        self.assertEqual(ctx.exception.status, 0)
        self.assert_clean(str(ctx.exception))


class Redirects(unittest.TestCase):
    """The default transport, with urllib's connection handlers faked: no socket is opened."""

    def answering(self, status, location=None, body=b""):
        """Patch both connection handlers. The first request gets `status`, any later one a plain 200."""
        sent = []

        def opened(handler, req):
            sent.append((req.get_method(), req.full_url, req.get_header("Authorization")))
            first = len(sent) == 1
            headers = email.message.Message()
            if first and location:
                headers["Location"] = location
            response = urllib.response.addinfourl(io.BytesIO(body if first else b"{}"), headers, req.full_url,
                                                  status if first else 200)
            response.msg = "Invented"
            return response

        for handler, name in ((urllib.request.HTTPSHandler, "https_open"), (urllib.request.HTTPHandler, "http_open")):
            patch = mock.patch.object(handler, name, opened)
            patch.start()
            self.addCleanup(patch.stop)
        return sent

    def request(self, method):
        return Client("https://jira.test", "me@test", TOKEN).request(method, "/x", {} if method == "POST" else None)

    def refused(self, method, status, location):
        sent = self.answering(status, location)
        with self.assertRaises(ApiError) as ctx:
            self.request(method)
        self.assertEqual(sent, [(method, "https://jira.test/x", f"Basic {BASE64}")], "one request, to the site")
        self.assertEqual(ctx.exception.status, status)
        self.assertFalse(ctx.exception.refused_by_server, "a write answered so may have been carried out")
        self.assertIn("answered with a redirect", str(ctx.exception))
        return str(ctx.exception)

    def test_a_redirect_is_never_followed_on_a_get_or_a_post(self):
        for method in ("GET", "POST"):
            for status in (301, 302, 303, 307, 308):
                for location in ("https://other.example/landing", "http://jira.test/x"):
                    with self.subTest(method=method, status=status, location=location):
                        self.refused(method, status, location)

    def test_the_message_names_the_target_host_and_nothing_else_of_it(self):
        said = self.refused("GET", 302, "https://someone:pw@other.example:8443/landing?session=abc123#frag")
        self.assertIn("redirect to other.example;", said)
        for part in ("someone", "pw@", "8443", "landing", "session", "abc123", "frag"):
            self.assertNotIn(part, said)

    def test_a_target_with_no_usable_host_is_not_named(self):
        for location in (None, "/login?token=abc123", "https://[broken/?token=abc123"):
            with self.subTest(location=location):
                said = self.refused("GET", 302, location)
                self.assertIn("answered with a redirect; it was not followed", said)
                self.assertNotIn("abc123", said)

    def test_a_credential_in_the_target_host_is_removed(self):
        said = self.refused("GET", 302, f"https://{TOKEN}.other.example/")
        self.assertNotIn(TOKEN, said)

    def test_the_body_of_a_redirect_is_never_quoted(self):
        self.answering(302, "https://other.example/", body=b'<a href="https://other.example/?token=abc123">moved</a>')
        with self.assertRaises(ApiError) as ctx:
            self.request("GET")
        self.assertNotIn("abc123", str(ctx.exception))

    def test_an_ordinary_answer_and_an_error_status_still_come_through(self):
        self.answering(200, body=b'{"ok": true}')
        self.assertEqual(self.request("GET"), {"ok": True})
        self.answering(404, body=b"no such thing")
        with self.assertRaises(ApiError) as ctx:
            self.request("GET")
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("no such thing", str(ctx.exception))

    def test_any_status_of_300_or_more_is_an_error_whatever_the_transport(self):
        for status in (300, 302, 304, 399):
            with self.assertRaises(ApiError) as ctx:
                Client("https://jira.test", "me@test", TOKEN,
                       transport=lambda *a, status=status: (status, b"{}")).request("GET", "/x")
            self.assertNotIsInstance(ctx.exception, UnusableAnswer)
            self.assertEqual(ctx.exception.status, status)


if __name__ == "__main__":
    unittest.main()
