import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import stat
import tempfile
import threading
import unittest

from configure import configure, settings, save
from tools.setup_web import Wizard


class SetupWebTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.env = self.folder / ".env"
        self.server = Wizard(self.folder, settings, save)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.private = {"mode": "private", "url": "https://hub.example.com", "monitor": "no"}

    def request(self, path, status, data=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            auth = {"X-Muster-Setup": self.server.secret, "Origin": self.server.origin}
            auth.update(headers or {})
            if data is None:
                conn.request("GET", path, headers=headers or {})
            else:
                conn.request("POST", path, json.dumps(data), auth)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            body = response.read()
            self.assertNotIn(self.server.secret.encode(), body)
            return json.loads(body) if data is not None else body
        finally:
            conn.close()

    def test_loopback_and_session(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for path in ("/", "/setup.css", "/setup.js", "/style.css", "/icon.svg"):
            self.assertTrue(self.request(path, 200))
        self.request("/.env", 404)
        self.request("/", 403, headers={"Host": "bad.example.com"})
        for headers in ({"Host": "bad.example.com"}, {"Origin": "null"}, {"X-Muster-Setup": ""}):
            self.request("/review", 403, self.private, headers)
        self.request("/review", 400, dict(self.private, url="https://.."))
        self.request("/review", 400, dict(self.private, url="https://hub\nMUSTER_NAS=1"))
        self.request("/save", 409, {})
        self.assertFalse(self.env.exists())

    def test_private_review_and_commit(self):
        old = self.request("/review", 200, self.private)
        new = self.request("/review", 200, self.private)
        self.request("/save", 409, {"ticket": old["ticket"]})
        self.assertFalse(self.env.exists())
        self.request("/save", 200, {"ticket": new["ticket"]})
        self.assertTrue(self.server.done)
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.assertNotIn(new["password"], self.env.read_text())
        self.assertIn("MUSTER_SETUP_HASH=" + hashlib.sha256(new["password"].encode()).hexdigest(), self.env.read_text())
        self.request("/save", 403, {"ticket": new["ticket"]})

    def test_tailscale_and_existing_setup(self):
        values = dict(mode="tailscale", url="https://server.example.ts.net:8443", monitor="yes",
                      name="Server", hours="0", owner="you@example.com", image="ghcr.io/your-github-name/muster:latest")
        data = self.request("/review", 200, values)
        self.assertIsNone(data["password"])
        self.assertNotIn(self.server.pending[1]["MUSTER_PROXY_KEY"], json.dumps(data))
        self.env.write_text("keep")
        self.request("/save", 409, {"ticket": data["ticket"]})
        with self.assertRaises(SystemExit):
            configure(self.folder, browser=True)
        self.assertEqual(self.env.read_text(), "keep")
