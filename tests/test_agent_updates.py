import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch, Mock

from agent import launcher, main
from agent.spool import Spool
from hub.storage import Store
from hub.app import App
from tools.sign_agents import sign
from tools.verify_release import verify_release

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "project"
        (self.root / "hub").mkdir(parents=True)
        shutil.copytree(ROOT / "agent", self.root / "agent", ignore=shutil.ignore_patterns("__pycache__"))
        self.key = self.base / "key"
        self.cert = self.base / "cert"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=Example", "-keyout", self.key, "-out", self.cert],
                       check=True, capture_output=True)
        app = self.publish(1)
        path = "/updates/" + launcher.PLATFORM + ".json?after=1"
        self.assertEqual(app.handle("GET", path, {}, b"").status, 204)
        self.install = self.base / "installed"
        self.install.mkdir()
        with tarfile.open(fileobj=io.BytesIO(app.bundles[launcher.PLATFORM])) as tar:
            for member in tar:
                dest = self.install / member.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tar.extractfile(member).read())
        self.pin = json.loads((self.install / "agent/update-pin.json").read_text())
        self.home = self.base / "data"
        self.home.mkdir()

    def publish(self, number):
        sign(self.root, number, self.key, self.cert)
        return App(None, self.root, "https://hub.example.com", None, admin_hash="a" * 64)

    def release(self, number, platform=launcher.PLATFORM):
        response = self.publish(number).handle("GET", "/updates/" + platform + ".json", {}, b"")
        self.assertEqual(response.status, 200)
        return json.loads(response.body)

    def launch(self):
        return subprocess.run([sys.executable, "-m", "agent.main", "--home", self.home], cwd=self.install,
                              capture_output=True, text=True, timeout=60)

    def test_publication_requires_all_signatures_and_the_original_certificate(self):
        verify_release(self.root)
        manifest = self.root / "hub/agent-release.json"
        info = json.loads(manifest.read_text())
        info["linux"]["signature"] = info["mac"]["signature"]
        manifest.write_text(json.dumps(info))
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            verify_release(self.root)
        (self.root / "tools/release-cert.sha256").write_text("0" * 64)
        with self.assertRaises(ValueError):
            verify_release(self.root)
        with self.assertRaises(ValueError):
            self.publish(2)
        manifest.unlink()
        with self.assertRaises(ValueError):
            verify_release(self.root)

    def test_reject_tampering_and_wrong_platform(self):
        other = "windows" if launcher.PLATFORM == "mac" else "mac"
        with self.assertRaises(ValueError):
            launcher.authenticate(self.release(2, other), self.pin)
        signed = self.release(3)
        for field in ("payload", "signature"):
            bad = dict(signed)
            bad[field] = ("B" if bad[field][0] == "A" else "A") + bad[field][1:]
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                launcher.authenticate(bad, self.pin)
        with self.assertRaises(ValueError):
            self.publish(3)
        (self.root / "agent/main.py").write_text("changed")
        with self.assertRaises(ValueError):
            App(None, self.root, "https://hub.example.com", None)

    def test_real_restart_confirmation_crash_and_rollback(self):
        source = self.root / "agent/main.py"
        source.write_text('''def main(updates):
    if updates.trial:
        updates.started -= 31
        updates.reported("https://hub.example.com")
    print("healthy")
    return 0
''')
        good = self.release(2)
        updates = launcher.Updates(self.home, self.pin)
        with patch("agent.launcher.download", return_value=good):
            self.assertFalse(updates.reported("https://hub.example.com"))
            updates.worker.join(60)
        self.assertTrue(updates.reported("https://hub.example.com"))
        run = self.launch()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("healthy", run.stdout)
        source.write_text('raise RuntimeError("trial crash")')
        bad = self.release(3)
        self.assertTrue(launcher.Updates(self.home, self.pin).stage(bad))
        for _ in range(2):
            failed = self.launch()
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("trial crash", failed.stderr)
        recovered = self.launch()
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn("healthy", recovered.stdout)
        fresh = launcher.Updates(self.home, self.pin)
        self.assertEqual(fresh.status(), "Rolled back")
        self.assertFalse(fresh.stage(bad))
        self.assertFalse(fresh.stage(good))

    def test_interrupted_trial_gets_one_more_try(self):
        release = self.release(2)
        launcher.Updates(self.home, self.pin).stage(release)
        interrupted = launcher.Updates(self.home, self.pin)
        self.assertIsNotNone(interrupted.select())  # a reboot ends this process before it confirms
        retry = launcher.Updates(self.home, self.pin)
        self.assertNotEqual(retry.status(), "Rolled back")
        self.assertIsNotNone(retry.select())
        self.assertEqual(retry.status(), "Testing")
        retry.started -= 31
        retry.watchdog = Mock()
        with patch("builtins.print"):
            retry.reported("https://hub.example.com")
        confirmed = launcher.Updates(self.home, self.pin)
        self.assertIsNotNone(confirmed.select())
        self.assertIsNone(confirmed.trial)
        self.assertEqual(confirmed.status(), "Automatic")

    def test_confirming_the_first_try_ends_the_trial(self):
        launcher.Updates(self.home, self.pin).stage(self.release(2))
        updates = launcher.Updates(self.home, self.pin)
        updates.select()
        updates.started -= 31
        updates.watchdog = Mock()
        with patch("builtins.print"):
            updates.reported("https://hub.example.com")
        later = launcher.Updates(self.home, self.pin)
        self.assertIsNotNone(later.select())
        self.assertIsNone(later.trial)

    def test_each_release_gets_its_own_tries(self):
        launcher.Updates(self.home, self.pin).stage(self.release(2))
        for _ in range(2):
            self.assertIsNotNone(launcher.Updates(self.home, self.pin).select())
        updates = launcher.Updates(self.home, self.pin)
        self.assertIsNone(updates.select())
        self.assertEqual(updates.status(), "Rolled back")
        self.assertTrue(updates.stage(self.release(3)))
        for _ in range(2):
            self.assertIsNotNone(launcher.Updates(self.home, self.pin).select())
        self.assertIsNone(launcher.Updates(self.home, self.pin).select())

    def test_unverifiable_pending_release_is_not_retried(self):
        updates = launcher.Updates(self.home, self.pin)
        updates.save(highest=2, pending=dict(self.release(2), signature="AAAA"))
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            launcher.Updates(self.home, self.pin).select()
        after = launcher.Updates(self.home, self.pin)
        self.assertIsNone(after.select())
        self.assertEqual(after.status(), "Rolled back")

    def test_only_accepted_reports_confirm_the_release(self):
        store = Store(str(self.base / "hub.db"))
        self.addCleanup(store.db.close)
        device, token = store.enrol(store.new_code()[0], "Laptop", platform=launcher.PLATFORM)
        hub = self.publish(2)
        hub.store = store
        path = "/updates/" + launcher.PLATFORM + ".json"
        updates = launcher.Updates(self.home, self.pin)
        updates.stage(json.loads(hub.handle("GET", path, {}, b"").body))
        package = updates.select()
        updates.started -= 31
        updates.watchdog = Mock()
        updates.next_check = float("inf")

        def post(url, body, bearer):
            response = hub.handle("POST", "/api/report", {"Authorization": "Bearer " + bearer},
                                  json.dumps(body).encode())
            return response.status, json.loads(response.body)

        config = {"url": hub.url, "token": "invalid"}
        reporter = main.Reporter(config, Spool(self.home / "spool.json"), post, package["version"])

        def report(at):
            with self.assertRaises(StopIteration), patch("builtins.print"):
                main.send_loop(reporter, {"fast": {"at": at}}, self.home,
                               sleep=Mock(side_effect=StopIteration), updates=updates)

        report(1)
        self.assertEqual(updates.status(), "Testing")
        config["token"] = token
        reporter.next_try = 0
        report(2)
        updates.watchdog.cancel.assert_called_once()
        report(3)
        row, = store.overview(hub.versions)
        self.assertEqual((row["id"], row["agent_update"], row["outdated"]), (device, "Automatic", False))
        self.assertEqual(launcher.Updates(self.home, self.pin).select(), package)

    def test_watchdog_abandons_unresponsive_trial(self):
        (self.root / "agent/main.py").write_text(
            "import time\ndef main(updates):\n    time.sleep(45)\n")
        launcher.Updates(self.home, self.pin).stage(self.release(2))
        bootstrap = self.install / "agent/launcher.py"
        bootstrap.write_text(bootstrap.read_text().replace("TRIAL_TIMEOUT = 180", "TRIAL_TIMEOUT = 1"))
        for _ in range(2):
            result = self.launch()
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stderr, "")
        self.assertIsNone(launcher.Updates(self.home, self.pin).select())

    def test_report_required_for_confirmation(self):
        updates = launcher.Updates(self.home, self.pin)
        updates.stage(self.release(2))
        updates.select()
        updates.started = 0
        updates.watchdog = Mock()
        with patch("agent.launcher.time.monotonic", return_value=5):
            self.assertFalse(updates.reported("https://hub.example.com"))
        updates.watchdog.cancel.assert_not_called()
        self.assertIsNone(updates.state["active"])


class NetworkTest(unittest.TestCase):
    def test_https_only_no_redirects_or_oversize(self):
        with self.assertRaises(ValueError):
            launcher.download("http://hub.example.com")
        with patch("agent.launcher.http.client.HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 302
            with self.assertRaises(ValueError):
                launcher.download("https://hub.example.com")
            response.status = 200
            response.read.return_value = b"x" * (launcher.LIMIT + 1)
            with self.assertRaises(ValueError):
                launcher.download("https://hub.example.com")
            response.status = 404
            self.assertIsNone(launcher.download("https://hub.example.com"))
