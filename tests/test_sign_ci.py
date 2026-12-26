import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.sign_ci import run, sequence
from tools.verify_release import verify_release


class ReleaseSigningTest(unittest.TestCase):
    def test_version_order(self):
        versions = ["0.0.0", "0.6.0", "0.6.1", "0.10.0", "0.99999.99999", "1.0.0"]
        numbers = [sequence(v, "v" + v) for v in versions]
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertGreater(numbers[0], 1)
        for version in ("0.06.1", "1.2.3-test", "1.2.100000", "1.2"):
            with self.assertRaises(ValueError):
                sequence(version, "v" + version)
        with self.assertRaises(ValueError):
            sequence("1.2.3", "v1.2.4")

    def test_release_job(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "VERSION").write_text("1.2.3")
            (root / "hub").mkdir()
            (root / "tools").mkdir()
            shutil.copytree(Path(__file__).resolve().parents[1] / "agent", root / "agent")
            cert = root / "tools/release-cert.crt"
            key = root / "example.pem"
            with patch.dict(os.environ, GITHUB_REF_NAME="v1.2.3", MUSTER_SIGNING_PASSPHRASE="example"):
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-days", "1",
                                "-subj", "/CN=Example", "-keyout", key, "-out", cert,
                                "-passout", "env:MUSTER_SIGNING_PASSPHRASE"], check=True, capture_output=True)
                der = subprocess.check_output(["openssl", "x509", "-in", cert, "-outform", "DER"])
                (root / "tools/release-cert.sha256").write_text(hashlib.sha256(der).hexdigest())
                os.environ["MUSTER_SIGNING_KEY"] = key.read_text().strip()
                key.unlink()
                run(root)
                self.assertNotIn("MUSTER_SIGNING_KEY", os.environ)
                self.assertNotIn("MUSTER_SIGNING_PASSPHRASE", os.environ)
            verify_release(root)
            self.assertNotIn("PRIVATE KEY", (root / "hub/agent-release.json").read_text())
