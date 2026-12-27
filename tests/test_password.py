import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

from hub import server


class PasswordTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = dict(MUSTER_AUTH="password", MUSTER_URL="https://hub.example.com",
                        MUSTER_ADMIN_HASH=hashlib.sha256(b"test").hexdigest(),
                        MUSTER_DATA=folder.name, MUSTER_PORT="0", MUSTER_NAS="0")
        self.form = {"Origin": self.env["MUSTER_URL"], "Content-Type": "application/x-www-form-urlencoded"}
        self.login = "username=admin&password=test"

    def test_invalid_config(self):
        for change in (dict(MUSTER_ADMIN_HASH=""), dict(MUSTER_AUTH="unknown"),
                       dict(MUSTER_URL="https://host:65536"), dict(MUSTER_URL="http://hub.example.com"), dict(MUSTER_URL="https://host/path")):
            with patch.dict(os.environ, dict(self.env, **change), clear=True), self.assertRaises(SystemExit):
                server.create([])

    def test_dashboard_and_agent(self):
        with patch.dict(os.environ, self.env, clear=True):
            hub = server.create([])
        self.addCleanup(hub.app.store.db.close)
        self.addCleanup(hub.server_close)
        threading.Thread(target=hub.serve_forever, daemon=True).start()
        self.addCleanup(hub.shutdown)

        def request(path, status, headers=None, data=None):
            conn = HTTPConnection("127.0.0.1", hub.server_port, timeout=5)
            try:
                body = json.dumps(data) if isinstance(data, dict) else data
                conn.request("GET" if data is None else "POST", path, body, headers or {})
                response = conn.getresponse()
                self.assertEqual(response.status, status, path)
                self.assertIsNone(response.getheader("WWW-Authenticate"))
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.headers = response.headers
                return response.read()
            finally:
                conn.close()

        request("/", 303, {"Tailscale-User-Login": "owner@example.com"})
        self.assertEqual(self.headers["Location"], "/login")
        request("/settings", 303)
        self.assertIn(b'current-password', request("/login", 200))
        request("/style.css", 200)
        request("/api/settings", 401, {"Authorization": "Basic YWRtaW46dGVzdA=="})
        request("/login", 403, {}, self.login)
        request("/login", 403, dict(self.form, Origin="https://other.example.com"), self.login)
        request("/login", 415, {"Origin": self.env["MUSTER_URL"]}, self.login)
        error = request("/login", 401, self.form, "username=user&password=test")
        self.assertIn(b"Incorrect", error)
        self.assertNotIn(b"value=\"test\"", error)
        request("/login", 303, self.form, self.login)
        self.assertEqual(self.headers["Location"], "/")
        cookie = self.headers["Set-Cookie"]
        for flag in ("__Host-muster=", "Secure", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=43200"):
            self.assertIn(flag, cookie)
        self.auth = {"Cookie": cookie.split(";")[0]}
        self.assertIn(b"Sign out", request("/", 200, self.auth))
        request("/api/settings", 200, self.auth)
        request("/api/codes", 403, self.auth, {})
        admin = dict(self.auth, Origin=self.env["MUSTER_URL"])
        code = json.loads(request("/api/codes", 200, admin, {}))["code"]
        self.assertIn(b"'password' -ne 'password'", request("/install.ps1", 200))
        request("/agent.tar.gz", 200)
        agent = json.loads(request("/api/enrol", 200, {}, {"code": code, "name": "Laptop"}))
        bearer = {"Authorization": "Bearer " + agent["token"]}
        request("/api/settings", 401, bearer)
        request("/api/report", 401, self.auth, {"v": 1})
        request("/api/report", 200, bearer, {"v": 1, "fast": {}})
        request("/logout", 403, self.auth, {})
        request("/api/settings", 200, self.auth)
        request("/logout", 303, admin, {})
        self.assertIn("Max-Age=0", self.headers["Set-Cookie"])
        request("/api/settings", 401, self.auth)
        request("/api/report", 200, bearer, {"v": 1, "fast": {}})
        with patch("hub.app.monotonic", return_value=10**10) as clock:
            for _ in range(20):
                request("/login", 401, self.form, "username=admin&password=wrong")
                request("/api/enrol", 403, {}, {"code": "wrong"})
            request("/login", 429, self.form, self.login)
            request("/api/enrol", 429, {}, {"code": "wrong"})
            request("/api/report", 200, bearer, {"v": 1, "fast": {}})
            clock.return_value += 60
            request("/login", 303, self.form, self.login)
            request("/api/enrol", 403, {}, {"code": "wrong"})

    def test_tailscale_and_password(self):
        key = "k" * 32
        env = dict(self.env, MUSTER_AUTH="tailscale", MUSTER_OWNER="you@example.com", MUSTER_PROXY_KEY=key)
        with patch.dict(os.environ, env, clear=True):
            hub = server.create([])
        self.addCleanup(hub.server_close)
        self.addCleanup(hub.app.store.db.close)
        owner = {"Tailscale-User-Login": env["MUSTER_OWNER"]}

        def get(path, headers):
            return hub.app.handle("GET", "/" + key + path, headers, b"")

        self.assertEqual(get("/login", {}).status, 403)
        self.assertEqual(get("/", owner).status, 303)
        self.assertIn(b"'tailscale' -ne 'password'", get("/install.ps1", owner).body)
        result = hub.app.handle("POST", "/" + key + "/login", dict(owner, **self.form), self.login.encode())
        cookie = {"Cookie": result.cookie.split(";")[0]}
        self.assertEqual(get("/", cookie).status, 403)
        self.assertEqual(get("/", dict(owner, **cookie)).status, 200)
        with patch("hub.app.monotonic", return_value=10**10):
            self.assertEqual(get("/api/settings", dict(owner, **cookie)).status, 401)
