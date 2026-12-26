"""Runs the real install and uninstall scripts against a development hub, in a throwaway HOME."""
import json, os, plistlib, shutil, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

from hub import server

UNINSTALL = Path(__file__).resolve().parent.parent / "agent" / "uninstall.sh"
INSTALL = UNINSTALL.with_name("install.sh")


@unittest.skipUnless(shutil.which("sh"), "needs a Unix shell")
class WrongSystemTest(unittest.TestCase):
    def test_not_a_mac(self):
        for system in ("MINGW64_NT-10.0", "Linux"):
            with tempfile.TemporaryDirectory() as temp:
                home, bin_, calls = Path(temp) / "home", Path(temp) / "bin", Path(temp) / "calls"
                home.mkdir()
                bin_.mkdir()
                for name, body in (("uname", "echo %s" % system), ("curl", 'echo x >> "%s"' % calls.as_posix())):
                    (bin_ / name).write_bytes("\n".join(["#!/bin/sh", body, ""]).encode())
                    (bin_ / name).chmod(0o755)
                env = dict(os.environ, HOME=str(home), PATH=str(bin_) + os.pathsep + os.environ["PATH"])
                for code in (["CODE"], []):
                    done = subprocess.run([shutil.which("sh"), str(INSTALL)] + code, env=env,
                                          capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertEqual(done.stderr.strip(), "This installer is for macOS.", system)
                self.assertFalse(calls.exists())  # nothing downloaded, so the code is unused
                self.assertEqual(list(home.iterdir()), [])


@unittest.skipUnless(sys.platform == "darwin", "macOS installer")
class ScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / "ho me"
        bin_ = root / "bin"
        for d in (self.home, bin_, root / "data"):
            d.mkdir()
        self.calls = root / "calls"
        stub = bin_ / "launchctl"
        stub.write_text('#!/bin/sh\necho "$@" >> "%s"\n' % self.calls)
        stub.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        self.env.update(HOME=str(self.home), PATH="%s:%s" % (bin_, os.environ["PATH"]))
        with mock.patch.dict(os.environ, {"MUSTER_PORT": "0", "MUSTER_DATA": str(root / "data")}, clear=True):
            self.httpd = server.create(["--dev"])
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.app = self.home / "Library" / "Application Support" / "Muster"
        self.plist = self.home / "Library" / "LaunchAgents" / "local.muster.agent.plist"

    def install(self, code=None):
        url = self.httpd.app.url
        code = code or self.httpd.app.store.new_code()[0]
        return subprocess.run(["/bin/sh", "-c", "curl -fsSL '%s/install.sh' | sh -s -- %s" % (url, code)],
                              env=self.env, capture_output=True, text=True, timeout=90)

    def uninstall(self, script):
        return subprocess.run(["/bin/sh", str(script)], env=self.env, capture_output=True, text=True, timeout=60)

    def config(self):
        return json.loads((self.app / "config.json").read_text())

    def test_install(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.config()["url"], self.httpd.app.url)
        for name in ("agent/main.py", "agent/VERSION", "uninstall.sh", "temps"):
            self.assertTrue((self.app / name).is_file(), name)
        self.assertEqual((self.app / "agent" / "VERSION").read_text().strip(), self.httpd.app.versions["mac"])
        subprocess.run(["/usr/bin/plutil", "-lint", str(self.plist)], check=True, capture_output=True)
        plist = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(plist["Label"], "local.muster.agent")
        self.assertEqual(plist["ProgramArguments"],
                         ["/usr/bin/python3", "-m", "agent.main", "--home", str(self.app)])
        self.assertEqual((plist["WorkingDirectory"], plist["RunAtLoad"], plist["KeepAlive"]),
                         (str(self.app), True, True))
        self.assertIn("bootstrap gui/%d %s" % (os.getuid(), self.plist), self.calls.read_text())
        subprocess.run(["/usr/bin/python3", "-c", "import agent.main"], cwd=self.app, check=True)

    def test_reinstall_keeps_device(self):
        self.assertEqual(self.install().returncode, 0)
        first = self.config()
        (self.app / "removed").write_text("x")
        self.assertEqual(self.install().returncode, 0)
        store = self.httpd.app.store
        self.assertEqual(self.config()["device_id"], first["device_id"])
        self.assertEqual(store.device_for_token(self.config()["token"]), first["device_id"])
        self.assertFalse((self.app / "removed").exists())
        self.assertEqual(len(store.devices({})), 1)

    def test_retired_mac_rejoins(self):
        self.assertEqual(self.install().returncode, 0)
        first, store = self.config()["device_id"], self.httpd.app.store
        store.retire(first)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.config()["device_id"], first)
        self.assertEqual([d["id"] for d in store.devices({})], [first])

    def test_bad_code_leaves_install(self):
        self.assertEqual(self.install().returncode, 0)
        before, calls = self.config(), self.calls.read_text()
        done = self.install("WRONGCODE")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refused", done.stderr)
        self.assertEqual((self.config(), self.calls.read_text()), (before, calls))

    def test_install_needs_code(self):
        done = subprocess.run(["/bin/sh", "-c", "curl -fsSL '%s/install.sh' | sh" % self.httpd.app.url],
                              env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.app.exists())

    def test_uninstall_removes_all(self):
        self.assertEqual(self.install().returncode, 0)
        done = self.uninstall(self.app / "uninstall.sh")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(self.app.exists())
        self.assertFalse(self.plist.exists())
        self.assertIn("bootout gui/%d/local.muster.agent" % os.getuid(), self.calls.read_text())
        self.assertEqual(self.uninstall(UNINSTALL).returncode, 0)

    def test_uninstall_stops_a_running_agent(self):
        self.assertEqual(self.install().returncode, 0)
        # A stand-in with the agent's command line, as the login item would start it.
        running = subprocess.Popen(["/usr/bin/python3", "-c", "import time; time.sleep(60)",
                                    "-m", "agent.main", "--home", str(self.app)])
        self.addCleanup(running.kill)
        done = self.uninstall(self.app / "uninstall.sh")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIsNotNone(running.wait(timeout=10))


if __name__ == "__main__":
    unittest.main()
