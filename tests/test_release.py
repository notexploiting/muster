"""What gets published: the image must carry nothing personal, and compose must pull that image."""
import os, re, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock

from hub import server

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = {
    "Tailscale network name": r"\btail[0-9a-f]{4,}\b|[a-z0-9-]+\.(?<!example\.)ts\.net",
    "Tailscale or home network address": r"\b(100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168|10\.\d{1,3})\.\d{1,3}\.\d{1,3}\b",
    "email address": r"[A-Za-z0-9._+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}",
    "home folder path": r"/Users/[A-Za-z]|[A-Za-z]:\\Users\\[A-Za-z]|/volume\d/homes/",
    "Synology DDNS name": r"[a-z0-9-]+\.(myds\.me|synology\.me)",
    "access token": r"\b(?:gh[pousr]_|github_pat_|tskey-)[A-Za-z0-9_-]{16,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "configured secret": r"(?m)^MUSTER_(?:PROXY_KEY|GITHUB_TOKEN|ADMIN_HASH|SETUP_HASH)=.{16,}$",
}


def image_files():
    """Every file the Dockerfile copies into the image."""
    for source in re.findall(r"^COPY (\S+) ", (ROOT / "Dockerfile").read_text(), re.M):
        path = ROOT / source
        for f in [path] if path.is_file() else sorted(path.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                yield f


class ReleaseTest(unittest.TestCase):
    def test_image_has_nothing_personal(self):
        files = list(image_files())
        self.assertGreater(len(files), 15)
        found = ["%s: %s" % (f.relative_to(ROOT), what) for f in files
                 for what, pattern in PRIVATE.items() if re.search(pattern, f.read_text())]
        self.assertEqual(found, [])

    def test_windows_home_folders_count_as_private(self):
        self.assertRegex(r"C:\Users" + r"\someone\file", PRIVATE["home folder path"])

    def test_user_documentation_is_for_anyone(self):
        found = []
        for name in ("README.md", "AGENTS.md", "configure.py", ".env.example", "install-server.sh", "setup.sh",
                     "update.sh", "serve.sh", "compose.yaml", "compose.private.yaml", ".github/workflows/publish.yml"):
            text = (ROOT / name).read_text().replace("you@example.com", "").replace("100.64.0.0/10", "")
            found += ["%s: %s" % (name, what) for what, pattern in PRIVATE.items() if re.search(pattern, text)]
            self.assertNotIn("Task Scheduler >", text)
        self.assertEqual(found, [])

    @unittest.skipUnless((ROOT / ".git").exists(), "requires a Git checkout")
    def test_tracked_release_files(self):
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        found = []
        for name in filter(None, names):
            if name == "HANDOFF.md" or name.startswith("docs/superpowers/"):
                continue  # Private working notes are excluded from the public export.
            path = ROOT / name
            self.assertFalse(path.is_symlink(), name)
            self.assertNotIn(path.suffix, (".db", ".pem", ".key", ".sqlite"), name)
            self.assertNotEqual(path.name, ".env", name)
            text = re.sub(r"[A-Za-z]+@example[.]com", "", path.read_text(), flags=re.I)
            text = text.replace("100.64.0.0/10", "")
            if name in ("tests/test_readers.py", "tests/test_release.py"):
                text = text.replace("100.64.0.9", "")  # synthetic tunnel address
            found += ["%s: %s" % (name, what) for what, pattern in PRIVATE.items()
                      if re.search(pattern, text)]
        self.assertEqual(found, [])

    def test_dockerfile_copies_only_named_folders(self):
        # "COPY . ." would take .env, notes and history along.
        dockerfile = (ROOT / "Dockerfile").read_text()
        copies = re.findall(r"^COPY (.+)$", dockerfile, re.M)
        self.assertEqual([c for c in copies if "--from" not in c],
                         ["hub ./hub", "agent ./agent", "web ./web", "VERSION ./", "LICENSE ./"])
        self.assertEqual([c for c in copies if "--from" in c], [
            "--from=librespeed /out/librespeed-cli /usr/local/bin/librespeed-cli",
            "--from=librespeed /out/LICENSE /usr/local/share/librespeed-cli/LICENSE"])
        # The only download is LibreSpeed's release, refused unless it matches the checksum.
        self.assertEqual(re.findall(r"^ADD (.+)$", dockerfile, re.M), [
            "--checksum=sha256:78c94e6e9cdd69bc4c3fb393ef12a132363a0e9b3f725c5cfd193de5b66e11de "
            "https://github.com/librespeed/speedtest-cli/releases/download/v1.0.15/"
            "librespeed-cli_1.0.15_linux_amd64.tar.gz /tmp/librespeed.tar.gz",
            "--checksum=sha256:ebba182d9bc9cda28f2e1c3be829d71acd2440d4794b7aa7998ce4e40e8a2f0f "
            "https://github.com/librespeed/speedtest-cli/releases/download/v1.0.15/"
            "librespeed-cli_1.0.15_linux_arm64.tar.gz /tmp/librespeed.tar.gz"])
        self.assertIn("FROM speed-${TARGETARCH} AS librespeed", dockerfile)

    def test_default_nas_name_is_generic(self):
        with tempfile.TemporaryDirectory() as data:
            env = {"MUSTER_PORT": "0", "MUSTER_DATA": data, "MUSTER_NAS": "1"}
            with mock.patch.dict(os.environ, env, clear=True):
                httpd = server.create(["--dev"])
            self.addCleanup(httpd.server_close)
            self.assertEqual([d["name"] for d in httpd.app.store.devices({})], ["Server"])

    def test_compose_pulls_the_published_image(self):
        compose = (ROOT / "compose.yaml").read_text()
        self.assertIn("\n    image: ${MUSTER_IMAGE:?Set MUSTER_IMAGE in .env}\n", compose)
        self.assertNotRegex(compose, r"(?m)^\s+build:")

    def test_publishing_runs_tests_first(self):
        flow = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
        self.assertIn("${GITHUB_REPOSITORY,,}", flow)
        self.assertIn("${{ env.IMAGE }}:latest", flow)
        self.assertIn("needs: [test, test-windows, test-linux, test-images]", flow)
        signing, publishing = flow.split("  publish:\n")
        self.assertIn("environment: release", signing)
        self.assertIn("python3 -m tools.sign_ci", signing)
        self.assertIn("needs: sign", publishing)
        self.assertNotIn("MUSTER_SIGNING", publishing)
        self.assertNotIn("packages: write", signing)
        self.assertIn("arch: [amd64, arm64]", flow)
        self.assertIn("platforms: linux/amd64,linux/arm64", flow)
        self.assertLess(flow.index("python3 -m tools.verify_release"), flow.index("docker/login-action"))
        self.assertIn("python3 -m unittest discover", flow)
        for module in sorted(p.stem for p in (ROOT / "tests").glob("test_windows_*.py")):
            self.assertIn("tests." + module, flow)
        self.assertEqual(flow.count("if: startsWith(github.ref, 'refs/tags/')"), 2)  # tag check and publishing


if __name__ == "__main__":
    unittest.main()
