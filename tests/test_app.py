import io, json, os, re, tarfile, tempfile, threading, unittest, urllib.error, urllib.request
from pathlib import Path
from unittest import mock

from hub import server
from hub.app import App
from hub.bundle import build
from hub.storage import Store

ROOT = Path(__file__).resolve().parent.parent
URL = "https://nas.example.ts.net:8443"
OWNER = "owner@example.com"
KEY = "k" * 64
PAGE_ROUTES = ["/", "/app.js", "/style.css", "/api/devices", "/api/devices/x/history?range=hour",
               "/api/devices/x/speed?range=week", "/api/devices/x/timeline", "/timeline.js",
               "/install-linux.sh", "/agent-linux.tar.gz", "/install.sh", "/agent.tar.gz", "/install.ps1", "/agent-windows.tar.gz", "/api/settings",
               "/settings", "/settings.js", "/common.js", "/platform.js", "/charts.js", "/speed.js"]
POST_ROUTES = ["/api/codes", "/api/devices/x/retire", "/api/devices/x/delete", "/api/devices/x/clear", "/api/updates/check", "/api/enrol", "/api/report"]


def tree(directory):
    root = Path(directory)
    (root / "agent").mkdir()
    (root / "agent" / "main.py").write_text("print(1)\n")
    (root / "agent" / "install.sh").write_text("#!/bin/sh\nURL='__MUSTER_URL__'\n")
    (root / "agent" / "notes.txt").write_text("not shipped\n")
    (root / "agent" / "readers.py").write_text("mac = 1\n")
    (root / "agent" / "linux").mkdir()
    (root / "agent" / "linux" / "install.sh").write_text("__MUSTER_URL__")
    (root / "agent" / "windows").mkdir()
    (root / "agent" / "windows" / "readers.py").write_text("windows = 1\n")
    (root / "agent" / "windows" / "install.ps1").write_bytes(b"$url = '__MUSTER_URL__'\n")
    (root / "web").mkdir()
    for name in ("index.html", "app.js", "style.css", "settings.html", "settings.js", "common.js", "platform.js",
                 "charts.js", "speed.js", "timeline.js"):
        (root / "web" / name).write_text(name)
    return root


class AppTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tree(temp.name)
        self.store = Store(str(self.root / "muster.db"))
        self.app = App(self.store, self.root, URL, OWNER)

    def call(self, method, path, body=None, login=OWNER, **headers):
        sent = {} if login is None else {"Tailscale-User-Login": login}
        sent.update({k.replace("_", "-"): v for k, v in headers.items()})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        return self.app.handle(method, path, sent, body or b"")

    def page(self, path):
        return self.call("POST", path, {}, Origin=URL)

    def test_other_login_or_no_login_forbidden(self):
        for login in (None, "", "other@example.com"):
            for method, routes in (("GET", PAGE_ROUTES), ("POST", POST_ROUTES)):
                for path in routes:
                    self.assertEqual(self.call(method, path, {}, login=login, Origin=URL).status, 403, path)
        self.assertEqual(self.call("GET", "/api/devices", login="Owner@Example.com").status, 200)

    def test_proxy_key_required_in_front_of_every_path(self):
        # Anyone who reaches the port directly can send any login header, but does not know the key.
        app = App(self.store, self.root, URL, OWNER, key=KEY)
        headers = {"Tailscale-User-Login": OWNER, "Origin": URL}
        wrong = ("", "/" + "x" * 64, "/" + KEY[:-1], "/" + KEY + "k", "/%C3%A9", "/\xe9")
        for method, routes in (("GET", PAGE_ROUTES), ("POST", POST_ROUTES)):
            for path in routes:
                for prefix in wrong:
                    got = app.handle(method, prefix + path, headers, b"{}")
                    self.assertEqual(got.status, 403, prefix + path)
        self.assertEqual(app.handle("GET", "/" + KEY, headers, b"").status, 403)

    def test_proxy_key_is_removed_before_routing(self):
        app = App(self.store, self.root, URL, OWNER, key=KEY)
        headers = {"Tailscale-User-Login": OWNER, "Origin": URL}
        self.assertEqual(app.handle("GET", "/%s/" % KEY, headers, b"").body, b"index.html")
        self.assertEqual(app.handle("GET", "/%s/api/devices" % KEY, headers, b"").status, 200)
        made = app.handle("POST", "/%s/api/codes" % KEY, headers, b"{}")
        self.assertEqual(made.status, 200)
        self.assertNotIn(KEY.encode(), made.body)  # Macs use the public address, which has no key
        self.assertNotIn(KEY.encode(), app.handle("GET", "/%s/install.sh" % KEY, headers, b"").body)

    def test_proxy_key_does_not_replace_the_login(self):
        app = App(self.store, self.root, URL, OWNER, key=KEY)
        self.assertEqual(app.handle("GET", "/%s/api/devices" % KEY, {}, b"").status, 403)

    def test_speed_script_is_served(self):
        got = self.call("GET", "/speed.js")
        self.assertEqual((got.status, got.body), (200, b"speed.js"))

    def test_charts_script_is_served(self):
        got = self.call("GET", "/charts.js")
        self.assertEqual(got.status, 200)
        self.assertEqual(got.body, b"charts.js")

    def test_timeline_route(self):
        self.assertEqual(self.call("GET", "/timeline.js").body, b"timeline.js")
        self.assertEqual(self.call("GET", "/api/devices/x/timeline").status, 404)
        device, _ = self.store.enrol(self.store.new_code()[0], "Laptop")
        path = "/api/devices/%s/timeline" % device
        self.assertEqual(self.page(path).status, 404)
        for version in ("14.2", "14.3"):
            hardware = {"macos": version, "battery": {"capacity": "92%", "cycles": 71}}
            self.store.ingest(device, {"v": 1, "hardware": {"hardware": hardware}})
        got = self.call("GET", path)
        self.assertEqual(got.status, 200)
        data = json.loads(got.body)
        self.assertIn("macOS 14.3", data["events"][0]["text"])
        self.assertEqual(data["battery"][0]["capacity"], 92)
        self.assertEqual(data["battery"][0]["cycles"], 71)

    def test_speed_history_route(self):
        self.store.ensure_nas("NAS")
        self.store.ingest("nas", {"v": 1, "speed": {"at": 1, "failed": None, "result": {
            "t": self.store.clock(), "down": 9, "up": 1, "ping": 2, "server": "x"}}})
        got = self.call("GET", "/api/devices/nas/speed?range=week")
        self.assertEqual((got.status, json.loads(got.body)["points"][0][1:]), (200, [9, 1, 2, "x"]))
        self.assertEqual(self.call("GET", "/api/devices/x/speed?range=week").status, 404)
        self.assertEqual(self.call("GET", "/api/devices/nas/speed?range=month").status, 400)
        self.assertEqual(self.page("/api/devices/nas/speed").status, 404)

    def test_page_post_needs_same_origin(self):
        for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
            self.assertEqual(self.call("POST", "/api/codes", {}, **headers).status, 403)
        self.assertEqual(self.page("/api/codes").status, 200)

    def test_agent_post_with_origin_forbidden(self):
        for path in ("/api/enrol", "/api/report"):
            self.assertEqual(self.call("POST", path, {}, Origin=URL).status, 403)

    def test_add_report_retire_delete(self):
        made = json.loads(self.page("/api/codes").body)
        self.assertEqual(made["commands"], {
            "mac": "curl -fsSL '%s/install.sh' | sh -s -- %s" % (URL, made["code"]),
            "linux": "curl -fsSL '%s/install-linux.sh' | sh -s -- %s" % (URL, made["code"]),
            "windows": "& ([scriptblock]::Create((irm '%s/install.ps1'))) %s" % (URL, made["code"])})
        enrolled = self.call("POST", "/api/enrol", {"code": made["code"], "name": "Mac", "serial": "C02TEST00001"})
        self.assertEqual(enrolled.status, 200)
        agent = json.loads(enrolled.body)
        again = self.call("POST", "/api/enrol", {"code": made["code"], "name": "Mac"})
        self.assertEqual(again.status, 403)
        auth = "Bearer " + agent["token"]
        sent = self.call("POST", "/api/report", {"v": 1, "fast": {"cpu": {"busy": 3}}}, Authorization=auth)
        self.assertEqual((sent.status, json.loads(sent.body)), (200, {"ok": True, "want": ["slow", "hardware"]}))
        listed = json.loads(self.call("GET", "/api/devices").body)
        self.assertEqual([d["id"] for d in listed["devices"]], [agent["device_id"]])
        self.assertIn("now", listed)
        self.assertEqual(listed["devices"][0]["serial"], "C02TEST00001")
        history = self.call("GET", "/api/devices/%s/history?range=hour" % agent["device_id"])
        self.assertEqual(json.loads(history.body)["points"][0][1], 3)
        device = agent["device_id"]
        self.assertEqual(self.page("/api/devices/%s/remove" % device).status, 404)
        self.assertEqual(self.page("/api/devices/%s/retire" % device).status, 200)
        report = lambda: self.call("POST", "/api/report", {"v": 1, "fast": {}}, Authorization=auth).status
        self.assertEqual(report(), 410)
        self.assertEqual(self.page("/api/devices/%s/delete" % device).status, 200)
        self.assertEqual(report(), 410)

    def test_unknown_token_401(self):
        for headers in ({}, {"Authorization": "Bearer nope"}):
            self.assertEqual(self.call("POST", "/api/report", {"v": 1}, **headers).status, 401)

    def test_unknown_device_and_nas(self):
        self.store.ensure_nas("NAS")
        self.assertEqual(self.call("GET", "/api/devices/x/history?range=hour").status, 404)
        self.assertEqual(self.call("GET", "/api/devices/nas/history?range=month").status, 400)
        self.assertEqual(self.call("GET", "/api/devices/nas/history?range=all").status, 200)
        self.assertEqual(self.page("/api/devices/nas/clear").status, 200)
        self.assertEqual(self.page("/api/devices/x/clear").status, 404)
        for action in ("retire", "delete"):
            self.assertEqual(self.page("/api/devices/x/%s" % action).status, 404)
            self.assertEqual(self.page("/api/devices/nas/%s" % action).status, 400)

    def test_limits(self):
        self.assertEqual(self.call("POST", "/api/report", b" " * 262145).status, 413)
        for bad in (b"{", b"[1]", b"\xff", b"[" * 100000):
            self.assertEqual(self.call("POST", "/api/enrol", bad).status, 400)
        self.assertEqual(self.call("POST", "/api/enrol", {"code": 5}).status, 403)
        for path in ("/nope", "/../hub/app.py", "/web/app.js"):
            self.assertEqual(self.call("GET", path).status, 404)
        self.assertEqual(self.call("PUT", "/api/codes").status, 404)

    def test_settings(self):
        (self.root / "VERSION").write_text("9.9.9\n")
        app = App(self.store, self.root, URL, OWNER)
        self.assertEqual(self.app.release, "unknown")
        got = json.loads(app.handle("GET", "/api/settings", {"Tailscale-User-Login": OWNER}, b"").body)
        self.assertEqual((got["version"], got["agent_versions"]), ("9.9.9", app.versions))
        self.assertEqual(sorted(app.versions), ["linux", "mac", "windows"])
        self.assertIsInstance(got["database_bytes"], int)
        self.assertIsInstance(got["devices"], list)
        self.assertNotIn("token", json.dumps(got))

    def test_update_check(self):
        asked = []

        def fetch(repo, token, **k):
            asked.append((repo, token))
            return 200, b"0.3.0\n"
        (self.root / "VERSION").write_text("0.2.0\n")
        app = App(self.store, self.root, URL, OWNER, repo="me/muster", token="secret-gh-token", fetch=fetch)
        login = {"Tailscale-User-Login": OWNER}
        refused = app.handle("POST", "/api/updates/check", login, b"{}")
        self.assertEqual((refused.status, asked), (403, []))
        got = app.handle("POST", "/api/updates/check", dict(login, Origin=URL), b"{}")
        self.assertEqual(json.loads(got.body)["state"], "available")
        self.assertEqual(asked, [("me/muster", "secret-gh-token")])
        settings = app.handle("GET", "/api/settings", login, b"").body
        self.assertTrue(json.loads(settings)["updates_set_up"])
        for body in (got.body, settings):
            self.assertNotIn(b"secret-gh-token", body)
        self.assertFalse(json.loads(self.call("GET", "/api/settings").body)["updates_set_up"])

    def test_pages_have_no_inline_script(self):
        app = App(self.store, ROOT, URL, OWNER)
        for path in ("/", "/settings"):
            got = app.handle("GET", path, {"Tailscale-User-Login": OWNER}, b"")
            self.assertEqual(got.status, 200, path)
            for tag in re.findall(r"<script[^>]*>", got.body.decode()):
                self.assertIn("src=", tag)
        for path in ("/common.js", "/settings.js", "/platform.js"):
            self.assertEqual(app.handle("GET", path, {"Tailscale-User-Login": OWNER}, b"").status, 200)

    def test_files(self):
        got = self.call("GET", "/")
        self.assertEqual((got.status, got.body), (200, b"index.html"))
        self.assertTrue(got.content_type.startswith("text/html"))

    def test_icon(self):
        (self.root / "web" / "icon.svg").write_text("<svg/>")
        got = self.call("GET", "/icon.svg")
        self.assertEqual((got.status, got.content_type), (200, "image/svg+xml"))

    def test_unknown_platform_refused_and_code_survives(self):
        code = json.loads(self.page("/api/codes").body)["code"]
        for platform in ("unknown", 5, None, "", [], {}):
            got = self.call("POST", "/api/enrol", {"code": code, "name": "X", "platform": platform})
            self.assertEqual(got.status, 400, platform)
        ok = self.call("POST", "/api/enrol", {"code": code, "name": "PC", "platform": "windows"})
        self.assertEqual(ok.status, 200)
        self.assertEqual([d["kind"] for d in self.store.devices({})], ["windows"])

    def test_install_script_has_url(self):
        body = self.call("GET", "/install.sh").body.decode()
        self.assertIn(URL, body)
        self.assertNotIn("__MUSTER_URL__", body)

    def test_bundle_version_tracks_content(self):
        data, version = build(self.root / "agent")
        self.assertEqual(build(self.root / "agent"), (data, version))
        self.assertEqual(len(version), 12)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(sorted(tar.getnames()),
                             ["agent/VERSION", "agent/install.sh", "agent/main.py", "agent/readers.py"])
            self.assertEqual(tar.extractfile("agent/VERSION").read().decode().strip(), version)
        (self.root / "agent" / "main.py").write_text("print(2)\n")
        self.assertNotEqual(build(self.root / "agent")[1], version)

    def test_install_ps1_has_url(self):
        body = self.call("GET", "/install.ps1").body.decode()
        self.assertEqual(body, "$url = '%s'\n" % URL)

    def test_bundles_split_by_platform(self):
        for name in ("temps.c", "uninstall.sh"):
            (self.root / "agent" / name).write_text("mac only\n")
        names = {}
        for platform in ("mac", "windows", "linux"):
            with tarfile.open(fileobj=io.BytesIO(build(self.root / "agent", platform)[0])) as tar:
                names[platform] = sorted(tar.getnames())
        self.assertEqual(names["linux"], ["agent/VERSION", "agent/linux/install.sh", "agent/main.py"])
        self.assertEqual(names["mac"], ["agent/VERSION", "agent/install.sh", "agent/main.py", "agent/readers.py",
                                        "agent/temps.c", "agent/uninstall.sh"])
        self.assertEqual(names["windows"], ["agent/VERSION", "agent/main.py", "agent/windows/install.ps1",
                                            "agent/windows/readers.py"])

    def test_versions_move_independently(self):
        def versions():
            return [build(self.root / "agent", p)[1] for p in ("mac", "windows")]
        mac, windows = versions()
        (self.root / "agent" / "windows" / "install.ps1").write_text("new pin\n")
        self.assertEqual(versions()[0], mac)
        self.assertNotEqual(versions()[1], windows)
        mac, windows = versions()
        (self.root / "agent" / "main.py").write_text("print(3)\n")
        self.assertTrue(all(a != b for a, b in zip(versions(), (mac, windows))))

    def test_server_refuses_without_a_strong_proxy_key(self):
        for key in (None, "", "short", "k" * 31, "k" * 40 + "/x", "k" * 40 + " "):
            env = {"MUSTER_URL": URL, "MUSTER_OWNER": OWNER, "MUSTER_PORT": "0"}
            if key is not None:
                env["MUSTER_PROXY_KEY"] = key
            with mock.patch.dict(os.environ, env, clear=True), \
                    self.assertRaisesRegex(SystemExit, "MUSTER_PROXY_KEY"):
                server.create([])

    def test_server_passes_the_proxy_key_to_the_app(self):
        with tempfile.TemporaryDirectory() as data:
            env = {"MUSTER_URL": URL, "MUSTER_OWNER": OWNER, "MUSTER_PROXY_KEY": KEY,
                   "MUSTER_PORT": "0", "MUSTER_DATA": data, "MUSTER_NAS": "0"}
            with mock.patch.dict(os.environ, env, clear=True):
                httpd = server.create([])
            self.addCleanup(httpd.server_close)
            headers = {"Tailscale-User-Login": OWNER}
            self.assertEqual(httpd.app.handle("GET", "/api/devices", headers, b"").status, 403)
            self.assertEqual(httpd.app.handle("GET", "/%s/api/devices" % KEY, headers, b"").status, 200)

    def test_server_refuses_without_owner(self):
        for env in ({"MUSTER_URL": URL}, {"MUSTER_OWNER": OWNER}):
            with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
                server.main([])


class DevServerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = {"MUSTER_PORT": "0", "MUSTER_DATA": temp.name, "MUSTER_NAS": "0"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.httpd = server.create(["--dev"])
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.app.store.db.close)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def get(self, path, **headers):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(urllib.request.Request(self.url + path, headers=headers), timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_serves_locally_with_security_headers(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")
        status, headers, body = self.get("/api/devices")
        self.assertEqual((status, json.loads(body)["devices"]), (200, []))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Content-Security-Policy"], "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        self.assertEqual(headers["X-Frame-Options"], "DENY")  # no other site may frame the buttons

    def test_other_host_refused(self):
        self.assertEqual(self.get("/api/devices", Host="evil.example")[0], 403)

    def test_oversized_body_refused_before_reading(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/api/report")
        conn.putheader("Content-Length", "10000000")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)


if __name__ == "__main__":
    unittest.main()
