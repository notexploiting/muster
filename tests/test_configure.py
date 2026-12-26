import hashlib
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from configure import configure


class ConfigureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.env = self.folder / ".env"

    def setup_with(self, *answers):
        with patch("builtins.input", side_effect=answers), patch("builtins.print") as output:
            configure(self.folder)
        return output

    def test_private(self):
        output = self.setup_with("private", "https://hub.example.com/", "no")
        password = output.call_args_list[1][0][0]
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.assertNotIn(password, self.env.read_text())
        self.assertIn("MUSTER_ADMIN_HASH=" + hashlib.sha256(password.encode()).hexdigest(), self.env.read_text())
        self.assertIn("MUSTER_NAS=0", self.env.read_text())

    def test_tailscale(self):
        output = self.setup_with("tailscale", "https://server.example.ts.net:8443", "owner@example.com",
                                 "ghcr.io/your-github-name/muster/hub:latest", "yes", "Home server", "0")
        values = dict(line.split("=", 1) for line in self.env.read_text().splitlines())
        self.assertEqual(len(values["MUSTER_PROXY_KEY"]), 64)
        self.assertNotIn(values["MUSTER_PROXY_KEY"], str(output.mock_calls))
        self.assertEqual(values["MUSTER_NAS_NAME"], "Home server")
        self.assertEqual(values["MUSTER_SPEEDTEST_HOURS"], "0")

    def test_reject_invalid_and_existing(self):
        for answers in (("private", "http://hub"), ("private", "https://hub:65536"),
                        ("tailscale", "https://hub"), ("private", "https://hub", "yes", "bad$var")):
            with self.assertRaises(SystemExit):
                self.setup_with(*answers)
            self.assertFalse(self.env.exists())
        self.env.write_text("keep")
        with self.assertRaises(SystemExit):
            self.setup_with()
        self.assertEqual(self.env.read_text(), "keep")
