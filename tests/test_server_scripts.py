"""The scripts run on the server over SSH. docker and tailscale are stand-ins that note their calls."""
import os, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ServerScriptsTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()
        self.folder = self.work / "muster folder"
        self.folder.mkdir()
        self.calls = self.work / "calls"
        tools = self.work / "tools"
        tools.mkdir()
        for name in ("docker", "tailscale"):
            tool = tools / name
            tool.write_text('#!/bin/sh\necho "$PWD|%s $*" >> "$CALLS"\n'
                            # Tailscale repeats the address it serves, on both outputs here.
                            'for a; do last=$a; done\n'
                            'echo "|-- proxy $last"; echo "note $last" >&2\n'
                            '[ "$FAIL" != "$3" ] || exit 7\n' % name)
            tool.chmod(0o755)
        self.env = {"PATH": "%s:/usr/bin:/bin" % tools, "CALLS": str(self.calls), "FAIL": "none"}

    def run_script(self, name):
        shutil.copy(ROOT / name, self.folder / name)
        # Run from elsewhere, as `ssh server 'sudo sh /path/script.sh'` does.
        return subprocess.run(["/bin/sh", str(self.folder / name)], cwd=str(self.work), env=self.env,
                              capture_output=True, text=True)

    def made(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_update_pulls_then_restarts_from_its_own_folder(self):
        done = self.run_script("update.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.made(), ["%s|docker compose -p muster pull" % self.folder,
                                       "%s|docker compose -p muster up -d" % self.folder])

    def test_update_does_not_restart_after_a_failed_download(self):
        self.env["FAIL"] = "muster"  # the third word of both docker calls
        done = self.run_script("update.sh")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(len(self.made()), 1)

    def test_serve_adds_the_key_from_env_even_with_windows_line_ends(self):
        (self.folder / ".env").write_bytes(b"MUSTER_URL=x\r\nMUSTER_PROXY_KEY=abc123\r\n")
        done = self.run_script("serve.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([c.split("|")[1] for c in self.made()],
                         ["tailscale serve --bg --https=8443 http://127.0.0.1:8787/abc123"])

    def test_serve_never_prints_the_key(self):
        (self.folder / ".env").write_text("MUSTER_PROXY_KEY=abc123\n")
        done = self.run_script("serve.sh")
        self.assertNotIn("abc123", done.stdout + done.stderr)
        self.assertIn("|-- proxy http://127.0.0.1:8787/(key hidden)", done.stdout)
        self.assertIn("note http://127.0.0.1:8787/(key hidden)", done.stdout)

    def test_serve_reports_a_tailscale_failure(self):
        (self.folder / ".env").write_text("MUSTER_PROXY_KEY=abc123\n")
        self.env["FAIL"] = "--https=8443"  # the third word of the tailscale call
        done = self.run_script("serve.sh")
        self.assertNotEqual(done.returncode, 0)

    def test_serve_refuses_an_empty_key(self):
        (self.folder / ".env").write_text("MUSTER_PROXY_KEY=\n")
        done = self.run_script("serve.sh")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("MUSTER_PROXY_KEY", done.stderr)
        self.assertEqual(self.made(), [])


if __name__ == "__main__":
    unittest.main()
