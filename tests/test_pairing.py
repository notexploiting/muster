import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent import enrol
from hub.app import App
from hub.storage import Store


URL = "https://hub.example.com"
ROOT = Path(__file__).resolve().parents[1]


class PairingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.store = Store(str(self.home / "test.db"))
        self.addCleanup(self.store.db.close)
        self.app = App(self.store, ROOT, URL, None, admin_hash=hashlib.sha256(b"test").hexdigest())
        self.browser = {"Origin": URL, "Content-Type": "application/x-www-form-urlencoded"}
        login = self.app.handle("POST", "/login?setup", self.browser, b"username=admin&password=test")
        self.assertEqual(login.location, "/setup")
        self.browser["Cookie"] = login.cookie.split(";")[0]
        self.device = {"name": "Laptop", "platform": "linux"}

    def request(self, action, data, status=200, headers=None):
        response = self.app.handle("POST", "/api/setup/" + action, headers or {}, json.dumps(data).encode())
        self.assertEqual(response.status, status, response.body)
        return json.loads(response.body)

    def test_login_and_approval_required(self):
        get = lambda path: self.app.handle("GET", path, {}, b"")
        self.assertEqual(get("/setup").location, "/login?setup")
        self.assertIn(b'action="/login?setup"', get("/login?setup").body)
        self.assertEqual(get("/api/setup/commands").status, 401)
        self.assertIn(b"Sign out", self.app.handle("GET", "/setup", self.browser, b"").body)
        self.request("start", {"device": self.device}, 403, self.browser)
        poll = self.request("start", {"device": self.device})
        poll["device"] = self.device
        code = {"code": poll["code"]}
        self.request("poll", poll, 202)
        self.request("approve", code, 401, {"Origin": URL})
        self.request("approve", code, 403, dict(self.browser, Origin="https://other.example.com"))
        review = self.request("review", code, headers=self.browser)
        self.assertEqual(review["name"], "Laptop")
        self.assertNotIn("secret", review)
        self.request("approve", code, headers=self.browser)
        self.request("approve", code, 409, self.browser)
        self.request("poll", dict(poll, secret="wrong"), 403)
        self.request("poll", dict(poll, device={"platform": []}), 403)
        self.request("poll", dict(poll, device=dict(self.device, name="Other")), 403)
        self.request("poll", poll, 403, self.browser)
        identity = self.request("poll", poll)
        self.request("poll", poll, 403)
        auth = {"Authorization": "Bearer " + identity["token"]}
        for version, expected in (("old", "enrolled"), (self.app.versions["linux"], "connected")):
            report = {"v": 1, "agent_version": version, "fast": {"agent_update": "Automatic"}}
            result = self.app.handle("POST", "/api/report", auth, json.dumps(report).encode())
            self.assertEqual(result.status, 200)
            state = self.request("review", code, headers=self.browser)
            self.assertEqual(state["state"], expected)
        self.assertEqual(state["update"], "Automatic")
        self.assertNotIn("token", state)

    def test_reject_and_expire(self):
        for action in ("deny", "approve"):
            poll = self.request("start", {"device": self.device})
            poll["device"] = self.device
            code = {"code": poll["code"]}
            self.request(action, code, headers=self.browser)
            if action == "deny":
                self.request("poll", poll, 403)
            with patch("hub.pairing.monotonic", return_value=10**10):
                self.request("poll", poll, 403)
                self.request("review", code, 404, self.browser)
        self.assertFalse(self.store.devices({}))

    def test_start_limit_and_validation(self):
        self.request("start", {"device": {"platform": []}}, 400)
        for _ in range(19):
            self.request("start", {"device": self.device})
        self.request("start", {"device": self.device}, 429)

    @patch("agent.enrol.open_setup")
    @patch("agent.enrol.time.sleep")
    def test_installer_on_each_platform(self, sleep, opened):
        def post(url, data):
            action = url.split("/")[-1]
            response = self.request(action, data)
            if action == "start":
                self.request("approve", {"code": response["code"]}, headers=self.browser)
            return 200, response

        commands = self.app.handle("GET", "/api/setup/commands", self.browser, b"")
        for platform, cmd in json.loads(commands.body)["commands"].items():
            self.assertTrue(cmd.endswith(" setup"))
            home = self.home / platform
            with patch("builtins.print"):
                first = enrol.enrol(URL, "setup", home, "Laptop", post=post, platform=platform)
                again = enrol.enrol(URL, "setup", home, "Laptop", post=post, platform=platform)
            self.assertEqual(first["device_id"], again["device_id"])
            self.assertEqual(json.loads((home / "config.json").read_text()), again)
            with self.assertRaisesRegex(SystemExit, "another server"):
                enrol.enrol("https://other.example.com", "setup", home, "Laptop", post=post, platform=platform)
        self.assertEqual(opened.call_count, 6)
        opened.assert_called_with(URL + "/setup")
