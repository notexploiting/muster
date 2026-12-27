import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from hub import account, server


class AccountTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.url = "https://hub.example.com"
        self.code = "initial setup code"
        self.fields = dict(username="example", current=self.code, new="correct horse and river",
                           confirm="correct horse and river")
        self.env = dict(MUSTER_AUTH="password", MUSTER_URL=self.url, MUSTER_PORT="0", MUSTER_NAS="0",
                        MUSTER_DATA=folder.name, MUSTER_SETUP_HASH=hashlib.sha256(self.code.encode()).hexdigest())
        self.start()

    def start(self):
        with patch.dict(os.environ, self.env, clear=True):
            hub = server.create([])
        self.addCleanup(hub.app.store.db.close)
        self.addCleanup(hub.server_close)
        self.app = hub.app

    def request(self, path, form=None, cookie="", origin=None):
        headers = {"Cookie": cookie}
        if form is not None:
            headers.update({"Origin": self.url if origin is None else origin,
                            "Content-Type": "application/x-www-form-urlencoded"})
        return self.app.handle("GET" if form is None else "POST", path, headers, urlencode(form or {}).encode())

    def login(self, password, username="example"):
        return self.request("/login", dict(username=username, password=password))

    def test_first_run_is_protected_and_persistent(self):
        self.assertEqual(self.request("/").location, "/account")
        self.assertEqual(self.request("/setup").location, "/account?setup")
        self.assertIn(b"One-time setup code", self.request("/account").body)
        self.assertEqual(self.login(self.code, "admin").status, 401)
        self.assertEqual(self.request("/api/settings").status, 401)
        self.assertEqual(self.request("/account", self.fields, origin="https://other.example.com").status, 403)
        for changes, status in ((dict(current="bad"), 401), (dict(confirm="wrong"), 400),
                                (dict(new="short", confirm="short"), 400), (dict(username="<script>"), 400)):
            self.assertEqual(self.request("/account", dict(self.fields, **changes)).status, status)
        self.assertIsNone(account.current(self.app.store))
        self.assertEqual(self.request("/account?setup", self.fields).location, "/login?setup")
        self.assertTrue(account.current(self.app.store)[1].startswith("$argon2id$"))
        with self.assertRaises(ValueError):
            account.save(self.app.store, None, "other", self.code, self.code)
        self.start()
        self.assertEqual(self.request("/account", self.fields).status, 401)
        self.assertEqual(self.login(self.code, "admin").status, 401)
        self.assertEqual(self.login(self.fields["new"]).location, "/")

    def test_update_legacy_and_reset(self):
        self.env["MUSTER_ADMIN_HASH"] = self.env.pop("MUSTER_SETUP_HASH")
        self.start()
        original = self.login(self.code, "admin").cookie.split(";")[0]
        self.assertIn(b"Change password", self.request("/settings", cookie=original).body)
        self.assertEqual(self.request("/account", self.fields).status, 401)
        self.assertEqual(self.request("/account", dict(self.fields, current="wrong"), original).status, 401)
        self.assertEqual(self.request("/account", self.fields, original).location, "/login")
        self.assertEqual(self.request("/api/settings", cookie=original).status, 401)
        self.assertEqual(self.login(self.code, "admin").status, 401)
        self.start()
        saved = self.login(self.fields["new"]).cookie.split(";")[0]
        self.assertEqual(self.request("/api/settings", cookie=saved).status, 200)
        reset = "a newly recovered login"
        with patch.dict(os.environ, self.env, clear=True), patch("getpass.getpass", return_value=reset), patch("builtins.print"):
            account.recover()
        self.assertEqual(self.request("/api/settings", cookie=saved).status, 401)
        self.assertEqual(self.login(self.fields["new"]).status, 401)
        self.assertEqual(self.login(reset).status, 303)

    def test_conflicting_configuration(self):
        with patch.dict(os.environ, dict(self.env, MUSTER_ADMIN_HASH="a" * 64), clear=True), self.assertRaises(SystemExit):
            server.create([])
