"""Linux agent tests using a temporary hub, home folder and systemd stand-in."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
import threading
import unittest
from unittest.mock import patch

from agent import enrol, main
from agent.collect import collect
from agent.linux.readers import LinuxCollector
from hub import server
from hub.app import App
from hub.storage import Store
from hub.bundle import build
from tests.test_nas import CPUINFO, MEMINFO, NET, STAT, write

ROOT = Path(__file__).resolve().parents[1]


class LinuxTest(unittest.TestCase):
    def test_parts_and_deltas(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, "proc/stat", STAT % (10, 5, 85, 0))
            write(root, "proc/meminfo", MEMINFO)
            write(root, "proc/uptime", "100 20")
            write(root, "proc/loadavg", "1.0 0.5 0.25 1/10 20")
            write(root, "proc/net/dev", NET % (1000, 2000))
            write(root, "proc/cpuinfo", CPUINFO + "Serial: private")
            write(root, "proc/sys/kernel/osrelease", "6.1")
            write(root, "os-release", 'PRETTY_NAME="Example Linux"')
            collector = LinuxCollector(root / "proc", hwmon=root / "hwmon", volume=root,
                                       os_release=root / "os-release")
            fast, slow, hardware = collector.parts()
            with patch("agent.linux.readers.time.monotonic", side_effect=[1, 6]):
                first = collect(fast)
                self.assertNotIn("temps", first)
                self.assertNotIn("cpu", first)
                write(root, "proc/stat", STAT % (40, 15, 145, 0))
                write(root, "proc/net/dev", NET % (6000, 3000))
                write(root, "hwmon/hwmon0/name", "coretemp")
                write(root, "hwmon/hwmon0/temp1_input", "47000")
                second = collect(fast)
            self.assertEqual(second["temps"]["chip_max"], 47)
            self.assertEqual(second["network"][0]["down"], 1000)
            self.assertEqual(second["cpu"]["busy"], 40)
            self.assertEqual(second["cpu"]["cores"], 2)
            self.assertEqual(second["memory"]["free_pct"], 25)
            self.assertGreater(collect(slow)["disk"]["total"], 0)
            info = collect(hardware)["hardware"]
            self.assertEqual((info["os"], info["kernel"], info["platform"]), ("Example Linux", "Linux 6.1", "linux"))
            self.assertNotIn("private", json.dumps(info))
            self.assertEqual([n for n, _, _ in main.parts(root, "linux")], ["fast", "slow", "hardware"])

    def test_report_reaches_device_history_and_preserves_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(str(Path(folder) / "example.db"))
            self.addCleanup(store.db.close)
            hub = App(store, ROOT, "https://hub.example.com", None, admin_hash="a" * 64)
            body = {"platform": "linux", "code": store.new_code()[0], "name": "Example", "serial": "IGNORED000"}
            response = hub.handle("POST", "/api/enrol", {}, json.dumps(body).encode())
            self.assertEqual(response.status, 200)
            identity = json.loads(response.body)
            auth = {"Authorization": "Bearer " + identity["token"]}
            report = {"v": 1, "agent_version": hub.versions["linux"], "fast": {"cpu": {"busy": 40}}}
            result = hub.handle("POST", "/api/report", auth, json.dumps(report).encode())
            self.assertEqual(result.status, 200)
            device, = store.devices(hub.versions)
            self.assertEqual((device["status"], device["serial"], device["outdated"]), ("online", None, False))
            self.assertEqual(store.history(identity["device_id"], "hour")["points"][0][1], 40)
            self.assertEqual(store.enrol(store.new_code()[0], "Renamed", identity["token"], platform="linux"),
                             (identity["device_id"], identity["token"]))

    def test_linux_enrolment_uses_hostname_only(self):
        with patch.object(sys, "platform", "linux"), patch.object(enrol, "enrol") as send, \
                patch.object(enrol.socket, "gethostname", return_value="Laptop"):
            enrol.main(["https://hub.example.com", "CODE", "--home", "folder"])
            send.assert_called_once_with("https://hub.example.com", "CODE", "folder", "Laptop", None, platform="linux")

    def test_platform_isolation(self):
        for platform in ("linux", "windows", "mac"):
            with tarfile.open(fileobj=io.BytesIO(build(ROOT / "agent", platform)[0])) as tar:
                names = tar.getnames()
            self.assertEqual("agent/linux/readers.py" in names, platform == "linux")
            self.assertEqual("agent/windows/readers.py" in names, platform == "windows")
            self.assertEqual("agent/temps.c" in names, platform == "mac")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux procfs")
    def test_native_readings(self):
        fast, slow, hardware = LinuxCollector().parts()
        self.assertGreater(collect(fast)["memory"]["total"], 0)
        self.assertGreater(collect(slow)["disk"]["total"], 0)
        self.assertEqual(collect(hardware)["hardware"]["platform"], "linux")


class InstallerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "test home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        for tool, script in {"systemctl": 'echo "$@" >> "$CALLS"', "uname": "echo Linux", "id": "echo 1000"}.items():
            path = self.bin / tool
            path.write_text("#!/bin/sh\n" + script + "\n")
            path.chmod(0o755)
        self.env = {"HOME": str(self.home), "CALLS": str(self.calls), "PATH": str(self.bin) + ":/usr/bin:/bin"}
        with patch.dict(os.environ, {"MUSTER_PORT": "0", "MUSTER_DATA": tmp.name}, clear=True):
            self.httpd = server.create(["--dev"])
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.hub = self.httpd.app
        self.app = self.home / ".local/share/muster-agent"

    def install(self, code):
        script = self.hub.handle("GET", "/install-linux.sh", {}, b"").body.decode()
        if sys.platform != "linux":
            # Exercise the same shell and enrollment on macOS with a simulated platform.
            script = script.replace(' or sys.platform != "linux"', '').replace(
                "-m agent.enrol", """-c 'from agent import enrol; import sys; sys.platform="linux"; enrol.main()'""")
        return subprocess.run(["sh", "-s", "--", code], input=script, capture_output=True,
                              text=True, env=self.env, timeout=30)

    @unittest.skipUnless(sys.platform == "linux", "native Linux agent")
    def test_installed_agent_reports_to_hub(self):
        result = self.install(self.hub.store.new_code()[0])
        self.assertEqual(result.returncode, 0, result.stderr)
        process = subprocess.Popen(["/usr/bin/python3", "-E", "-s", "-B", "-m", "agent.main",
                                    "--home", self.app], cwd=self.app, env=self.env,
                                   stdout=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                self.assertIsNone(process.poll())
                row, = self.hub.store.devices(self.hub.versions)
                if "cpu" in row["sections"].get("fast", {}) and "hardware" in row["sections"]:
                    break
                time.sleep(0.25)
            self.assertEqual(row["status"], "online")
            self.assertFalse(row["outdated"])
            self.assertIn("busy", row["sections"]["fast"]["cpu"])
            self.assertEqual(row["sections"]["hardware"]["hardware"]["platform"], "linux")
            self.hub.store.retire(row["id"])
            self.assertEqual(process.wait(timeout=15), 0)
            self.assertTrue((self.app / "removed").exists())
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)

    def test_refuses_root_and_wrong_system(self):
        for tool, value in (("uname", "Darwin"), ("id", "0")):
            path = self.bin / tool
            original = path.read_text()
            path.write_text("#!/bin/sh\necho " + value + "\n")
            self.assertNotEqual(self.install("CODE").returncode, 0)
            self.assertFalse(self.calls.exists())
            self.assertFalse(self.app.exists())
            path.write_text(original)

    def test_lifecycle(self):
        result = self.install(self.hub.store.new_code()[0])
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads((self.app / "config.json").read_text())
        unit = self.home / ".config/systemd/user/muster-agent.service"
        self.assertIn("Restart=on-failure", unit.read_text())
        self.assertIn("enable --now", self.calls.read_text())
        self.assertEqual(self.hub.store.devices({})[0]["kind"], "linux")
        self.assertNotEqual(self.install("BAD").returncode, 0)
        self.assertNotIn("--user stop", self.calls.read_text())
        self.assertEqual(json.loads((self.app / "config.json").read_text()), config)
        self.hub.store.retire(config["device_id"])
        (self.app / "removed").touch()
        result = self.install(self.hub.store.new_code()[0])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.app / "removed").exists())
        self.assertEqual(self.hub.store.devices({})[0]["id"], config["device_id"])
        subprocess.run(["sh", self.app / "agent/linux/uninstall.sh"], env=self.env, check=True, capture_output=True)
        self.assertFalse(unit.exists())
        self.assertFalse(self.app.exists())
        self.assertIn("disable --now", self.calls.read_text())
