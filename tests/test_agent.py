import contextlib, io, json, os, stat, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from agent import enrol, main, transport
from agent.spool import Spool

IOREG = '  "IOPlatformUUID" = "SECRET-UUID"\n  "IOPlatformSerialNumber" = "C02TEST00001"\n'
CONFIG = {"url": "https://hub", "device_id": "abc", "token": "secret"}


def sample(t, cpu=10):
    return {"at": t, "cpu": {"busy": cpu}}


class Hub:
    """Stands in for transport.post."""

    def __init__(self, status=200, want=()):
        self.status, self.want, self.calls = status, list(want), []

    def __call__(self, url, body, token=None, timeout=10):
        self.calls.append((url, json.loads(json.dumps(body)), token))
        if self.status is None:
            raise OSError("unreachable")
        return self.status, {"ok": True, "want": self.want}


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.now = 0
        self.hub = Hub()
        self.spool = Spool(self.home / "spool.json")
        self.reporter = main.Reporter(CONFIG, self.spool, self.hub, "v1", clock=lambda: self.now)

    def tick(self, t, **sections):
        self.now = t
        sections.setdefault("fast", sample(60 + t))
        return self.reporter.tick(sections)


class CollectorTest(unittest.TestCase):
    def test_hardware_on_start_hourly_and_after_sleep(self):
        now, readings, sections = 0, [], {}

        def read():
            readings.append(now)
            return {"battery": {"cycles": len(readings)}}

        def sleep(seconds):
            nonlocal now
            self.assertLessEqual(seconds, 30)
            if len(readings) == 3:
                raise KeyboardInterrupt
            now += seconds
            if len(readings) == 2 and now < 2 * main.HOURLY:
                now += 8 * main.HOURLY  # the laptop was closed overnight

        with self.assertRaises(KeyboardInterrupt):
            main.collector(sections, "hardware", main.HOURLY, {"hardware": read}, lambda: now, sleep)
        self.assertEqual(readings[:2], [0, main.HOURLY])
        self.assertLessEqual(readings[2] - 9 * main.HOURLY, 30)
        self.assertEqual(sections["hardware"]["hardware"]["battery"]["cycles"], 3)


class ReporterTest(Base):
    def test_report_contents(self):
        self.assertEqual(self.tick(0), "sent")
        url, body, token = self.hub.calls[0]
        self.assertEqual((url, token), ("https://hub/api/report", "secret"))
        self.assertEqual(body, {"v": 1, "agent_version": "v1", "fast": sample(60)})

    def test_failure_spools_and_backs_off(self):
        self.hub.status = None
        attempts = []
        for t in range(0, 140, 5):
            before = len(self.hub.calls)
            self.assertEqual(self.tick(t), "spooled")
            if len(self.hub.calls) > before:
                attempts.append(t)
        self.assertEqual(attempts, [0, 5, 15, 35, 75, 135])
        self.assertEqual(sum(item["n"] for item in self.spool.batch()), 28)

    def test_reconnect_sends_backfill_once(self):
        self.hub.status = None
        self.tick(0)
        self.hub.status = 200
        self.assertEqual(self.tick(5), "sent")
        self.assertEqual(self.hub.calls[-1][1]["backfill"],
                         [{"t": 60, "cpu": 10, "gpu": None, "ram": None, "temp": None, "n": 1,
                           "cpu_max": 10, "gpu_max": None, "ram_max": None, "temp_max": None}])
        self.tick(10)
        self.assertNotIn("backfill", self.hub.calls[-1][1])

    def test_failed_backfill_is_kept(self):
        self.hub.status = 500
        for t in (0, 5, 15):
            self.tick(t)
        self.assertEqual(sum(item["n"] for item in self.spool.batch()), 3)
        self.assertIn("backfill", self.hub.calls[-1][1])

    def test_unknown_token_retries(self):
        self.hub.status = 401
        self.assertEqual(self.tick(0), "spooled")
        self.assertEqual(self.tick(5), "spooled")
        self.assertEqual(len(self.hub.calls), 2)
        self.assertFalse((self.home / "removed").exists())

    def test_slow_sections_sent_when_new(self):
        slow = {"at": 1, "disk": {}}
        self.tick(0, slow=slow)
        self.tick(5, slow=slow)
        self.tick(10, slow={"at": 2, "disk": {}})
        self.assertEqual(["slow" in c[1] for c in self.hub.calls], [True, False, True])

    def test_wanted_sections_resent(self):
        hardware = {"at": 1, "hardware": {}}
        self.tick(0, hardware=hardware)
        self.hub.want = ["hardware"]
        self.tick(5, hardware=hardware)
        self.hub.want = []
        self.tick(10, hardware=hardware)
        self.tick(15, hardware=hardware)
        self.assertEqual(["hardware" in c[1] for c in self.hub.calls], [True, False, True, False])

    def test_sections_resent_after_failure(self):
        hardware = {"at": 1, "hardware": {}}
        self.hub.status = None
        self.tick(0, hardware=hardware)
        self.hub.status = 200
        self.tick(5, hardware=hardware)
        self.assertIn("hardware", self.hub.calls[-1][1])

    def test_speed_sent_once_and_again_after_failure(self):
        speed = {"at": 1, "result": None, "failed": 1}
        self.tick(0, speed=speed)
        self.tick(5, speed=speed)
        self.hub.status = 503
        self.tick(10, speed=speed)
        self.hub.status = 200
        self.tick(20, speed=speed)
        self.assertEqual(["speed" in c[1] for c in self.hub.calls], [True, False, False, True])
        self.assertEqual(self.hub.calls[0][1]["speed"], speed)

    @unittest.skipUnless(os.path.exists("/bin/sh"), "needs a Unix tool path")
    def test_speed_thread_only_with_the_tool(self):
        self.assertIsNone(main.speed_tester(self.home, path="/no/such/tool"))
        tester = main.speed_tester(self.home, path="/bin/sh")
        self.assertEqual(tester.path, self.home / "speed.json")

    def test_speed_loop_publishes_the_saved_result_before_testing(self):
        sections, steps = {}, []

        class Tester:
            def section(self):
                return {"at": 1} if steps else {"at": 0}

            def step(self):
                steps.append(dict(sections))

        def sleep(seconds):
            self.assertEqual(seconds, 30)
            if len(steps) == 2:
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            main.speed_loop(Tester(), sections, sleep=sleep)
        self.assertEqual(steps[0], {"speed": {"at": 0}})
        self.assertEqual(sections["speed"], {"at": 1})

    def stop_agent(self, home):
        """Run an agent from `home` until the hub tells it to stop, with HOME and launchctl faked.
        Returns the login item and the launchctl calls."""
        agents = self.home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        plist = agents / "local.muster.agent.plist"
        plist.write_text("x")
        stub = self.home / "launchctl"
        stub.write_text('#!/bin/sh\necho "$@" >> "%s/calls"\n' % self.home)
        stub.chmod(0o755)
        home.mkdir(parents=True, exist_ok=True)
        self.hub.status = 410
        with mock.patch.dict(os.environ, {"HOME": str(self.home),
                                          "PATH": "%s:%s" % (self.home, os.environ["PATH"])}):
            with contextlib.redirect_stdout(io.StringIO()):
                main.send_loop(self.reporter, {"fast": sample(60)}, home, sleep=lambda s: None)
        calls = self.home / "calls"
        return plist, calls.read_text().split() if calls.exists() else []

    @unittest.skipUnless(sys.platform == "darwin", "launchd")
    def test_removed_disables(self):
        home = self.home / "Library" / "Application Support" / "Muster"
        plist, calls = self.stop_agent(home)
        self.assertFalse(plist.exists())
        self.assertTrue((home / "removed").exists())
        self.assertEqual(calls, ["bootout", "gui/%d/local.muster.agent" % os.getuid()])

    @unittest.skipUnless(sys.platform == "darwin", "launchd")
    def test_removed_test_copy_leaves_the_installed_agent_alone(self):
        (self.home / "Library" / "Application Support" / "Muster").mkdir(parents=True)
        home = self.home / "test-agent"
        plist, calls = self.stop_agent(home)
        self.assertTrue(plist.exists())
        self.assertEqual(calls, [])
        self.assertTrue((home / "removed").exists())

    def test_one_tick_per_sample(self):
        sections = {"fast": sample(60)}
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 3:
                sections["fast"] = sample(65)
            if len(waits) == 6:
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()):
            main.send_loop(self.reporter, sections, self.home, sleep=sleep)
        self.assertEqual(len(self.hub.calls), 2)

    def test_removed_agent_does_not_start(self):
        (self.home / "removed").write_text("x")
        self.assertEqual(main.main(["--home", str(self.home)]), 0)


class SpoolTest(Base):
    def test_spool_minute_average_and_limit(self):
        self.spool.add(60, {"cpu": 10, "gpu": None})
        self.spool.add(65, {"cpu": 30, "gpu": 4})
        self.assertEqual(self.spool.batch(), [{"t": 60, "cpu": 20, "gpu": 4, "ram": None, "temp": None, "n": 2,
                                               "cpu_max": 30, "gpu_max": 4, "ram_max": None, "temp_max": None}])
        for i in range(2, 1442):
            self.spool.add(60 * i, {"cpu": 1})
        everything = self.spool.batch(5000)
        self.assertEqual((len(everything), everything[0]["t"], everything[-1]["t"]), (1440, 120, 86460))
        self.assertEqual(len(self.spool.batch()), 200)

    def test_spool_survives_restart(self):
        self.spool.add(60, {"cpu": 10})
        self.spool.add(120, {"cpu": 20})
        again = Spool(self.home / "spool.json")
        self.assertEqual([i["t"] for i in again.batch()], [60, 120])
        again.ack(again.batch(1))
        self.assertEqual([i["t"] for i in Spool(self.home / "spool.json").batch()], [120])

    def test_spool_without_peaks_loads(self):
        old = {"60": {"n": 2, "sum": {"cpu": 40, "gpu": 0, "ram": 0, "temp": 0},
                      "count": {"cpu": 2, "gpu": 0, "ram": 0, "temp": 0}}}
        (self.home / "spool.json").write_text(json.dumps(old))
        item = Spool(self.home / "spool.json").batch()[0]
        self.assertEqual((item["cpu"], item["cpu_max"], item["gpu_max"]), (20, 20, None))

    def test_corrupt_spool_starts_empty(self):
        for content in (b'{"1000"', b'[1]', b'{"60": 5}', b'\xff'):
            (self.home / "spool.json").write_bytes(content)
            self.assertEqual(Spool(self.home / "spool.json").batch(), [])


class EnrolTest(Base):
    def test_enrol_writes_private_config(self):
        calls = []

        def post(url, body, token=None, timeout=10):
            calls.append((url, body))
            return 200, {"device_id": "d1", "token": "t1"}

        config = enrol.enrol("https://hub/", "CODE", self.home / "new", "Mac", post=post)
        self.assertEqual(config, {"url": "https://hub", "device_id": "d1", "token": "t1"})
        path = self.home / "new" / "config.json"
        self.assertEqual(json.loads(path.read_text()), config)
        if sys.platform != "win32":  # Windows protects the folder instead
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        enrol.enrol("https://hub", "CODE2", self.home / "new", "Mac", post=post)
        self.assertEqual(calls[0], ("https://hub/api/enrol", {"code": "CODE", "name": "Mac"}))
        self.assertEqual(calls[1][1]["token"], "t1")

    def test_serial_number(self):
        ran = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=IOREG)
        self.assertEqual(enrol.serial_number(run=ran), "C02TEST00001")

        def broken(*a, **k):
            raise OSError("no ioreg")
        self.assertIsNone(enrol.serial_number(run=broken))
        empty = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="")
        self.assertIsNone(enrol.serial_number(run=empty))

    def test_enrol_sends_serial_but_does_not_keep_it(self):
        calls = []

        def post(url, body, token=None, timeout=10):
            calls.append(body)
            return 200, {"device_id": "d1", "token": "t1"}
        enrol.enrol("https://hub", "CODE", self.home / "new", "Mac", serial="C02TEST00001", post=post)
        self.assertEqual(calls[0], {"code": "CODE", "name": "Mac", "serial": "C02TEST00001"})
        self.assertNotIn("C02TEST00001", (self.home / "new" / "config.json").read_text())

    def test_enrol_refused(self):
        with self.assertRaises(SystemExit):
            enrol.enrol("https://hub", "CODE", self.home, "Mac", post=Hub(403))
        self.assertFalse((self.home / "config.json").exists())


class TransportTest(unittest.TestCase):
    def test_post(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                seen["auth"] = self.headers.get("Authorization")
                seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error": "no"}')

            def log_message(self, *args):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/x" % httpd.server_address[1]
        with mock.patch.dict(os.environ, {"http_proxy": "http://192.0.2.1:9"}):
            self.assertEqual(transport.post(url, {"a": 1}, "tok"), (401, {"error": "no"}))
        self.assertEqual(seen, {"auth": "Bearer tok", "body": {"a": 1}})
        httpd.shutdown()
        httpd.server_close()
        with self.assertRaises(OSError):
            transport.post(url, {}, timeout=2)


if __name__ == "__main__":
    unittest.main()
