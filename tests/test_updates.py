import json, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hub import updates

TOKEN = "test-token-value"


def answer(status, body=b""):
    return lambda repo, token, **k: (status, body)


class CheckTest(unittest.TestCase):
    def run_check(self, fetch, repo="me/muster", token=TOKEN):
        got = updates.check("0.2.0", repo, token, fetch=fetch)
        self.assertNotIn(TOKEN, json.dumps(got))
        return got

    def test_states(self):
        self.assertEqual(self.run_check(answer(200, b"0.2.0\n"))["state"], "current")
        self.assertEqual(self.run_check(answer(200, b"0.1.9"))["state"], "current")
        newer = self.run_check(answer(200, b"0.10.0\n"))
        self.assertEqual((newer["state"], newer["latest"]), ("available", "0.10.0"))
        self.assertEqual(newer["message"], "Version 0.10.0 is available. Update the NAS by hand: see the README.")
        for status in (302, 401, 403, 404, 500):
            self.assertEqual(self.run_check(answer(status))["state"], "failed")
        self.assertIn("expired", self.run_check(answer(401))["message"])
        for body in (b"<html>", b"", b"\xff", b"1." * 60):
            self.assertEqual(self.run_check(answer(200, body))["state"], "failed")

    def test_not_set_up_asks_nothing(self):
        def never(*a, **k):
            raise AssertionError("asked GitHub")
        for repo, token in (("", TOKEN), ("me/muster", ""), (None, None)):
            self.assertEqual(self.run_check(never, repo, token)["state"], "not_set_up")
        self.assertEqual(self.run_check(never, "../x?y", TOKEN)["state"], "failed")

    def test_errors_do_not_show_token(self):
        def broken(repo, token, **k):
            raise ValueError("Invalid header value %r" % token)
        got = self.run_check(broken)
        self.assertEqual((got["state"], got["message"]), ("failed", "Could not reach GitHub."))


class FetchTest(unittest.TestCase):
    def serve(self, status, body=b"", location=None):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return "http://127.0.0.1:%d" % httpd.server_address[1], seen

    def test_asks_for_version_file(self):
        base, seen = self.serve(200, b"0.2.0\n")
        self.assertEqual(updates.fetch("me/muster", TOKEN, base=base), (200, b"0.2.0\n"))
        path, headers = seen[0]
        self.assertEqual(path, "/repos/me/muster/contents/VERSION?ref=main")
        self.assertEqual(headers["authorization"], "Bearer " + TOKEN)
        self.assertEqual(headers["accept"], "application/vnd.github.raw+json")
        self.assertEqual(headers["x-github-api-version"], "2022-11-28")
        self.assertEqual(headers["user-agent"], "Muster")

    def test_does_not_follow_redirects(self):
        base, seen = self.serve(302, location="/elsewhere")
        self.assertEqual(updates.fetch("me/muster", TOKEN, base=base)[0], 302)
        self.assertEqual(len(seen), 1)

    def test_unreachable(self):
        base, _ = self.serve(200)
        with self.assertRaises(OSError):
            updates.fetch("me/muster", TOKEN, base="http://127.0.0.1:1")


if __name__ == "__main__":
    unittest.main()
