import base64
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
        self.auth = {"Authorization": "Basic " + base64.b64encode(b"admin:test").decode()}

    def test_invalid_config(self):
        for change in (dict(MUSTER_ADMIN_HASH=""), dict(MUSTER_AUTH="unknown"),
                       dict(MUSTER_URL="https://host:65536"), dict(MUSTER_URL="http://hub.example.com"), dict(MUSTER_URL="https://host/path")):
            with patch.dict(os.environ, dict(self.env, **change), clear=True), self.assertRaises(SystemExit):
                server.create([])

    def test_dashboard_and_agent(self):
        with patch.dict(os.environ, self.env, clear=True):
            hub = server.create([])
        self.addCleanup(hub.server_close)
        threading.Thread(target=hub.serve_forever, daemon=True).start()
        self.addCleanup(hub.shutdown)

        def request(path, status, headers=None, data=None):
            conn = HTTPConnection("127.0.0.1", hub.server_port, timeout=5)
            try:
                body = None if data is None else json.dumps(data)
                conn.request("GET" if data is None else "POST", path, body, headers or {})
                response = conn.getresponse()
                self.assertEqual(response.status, status, path)
                if status == 401:
                    self.assertEqual(bool(response.getheader("WWW-Authenticate")), path != "/api/report")
                return response.read()
            finally:
                conn.close()

        request("/", 401, {"Tailscale-User-Login": "owner@example.com"})
        request("/api/devices", 401, {"Authorization": "Basic !!!"})
        request("/api/settings", 401, {"Authorization": "Basic YWRtaW46YmFk"})
        request("/", 200, self.auth)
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
        with patch("hub.app.monotonic", return_value=10**10) as clock:
            for _ in range(20):
                request("/", 401, {"Authorization": "Basic !!!"})
                request("/api/enrol", 403, {}, {"code": "wrong"})
            request("/", 429, self.auth)
            request("/api/enrol", 429, {}, {"code": "wrong"})
            request("/api/report", 200, bearer, {"v": 1, "fast": {}})
            clock.return_value += 60
            request("/", 200, self.auth)
            request("/api/enrol", 403, {}, {"code": "wrong"})
