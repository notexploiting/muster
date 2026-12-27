"""install-server.sh end to end. ssh runs its command here; sudo, docker and tailscale are stand-ins."""
import os, shutil, stat, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUBS = {
    # Options, then the server name, then the command, as the real ssh takes them.
    "ssh": 'while :; do case "$1" in -t) shift;; -o) shift 2;; -O) exit 0;; *) break;; esac; done\n'
           'echo "ssh $1" >> "$CALLS"; shift; exec /bin/sh -c "$1"\n',
    "sudo": '[ "$1" = -H ] && shift; echo sudo >> "$CALLS"; exec "$@"\n',
    "docker": 'echo "docker $*" >> "$CALLS"; [ "$FAIL" != "$1" ] || exit 7\n',
    "tailscale": 'echo "tailscale $*" >> "$CALLS"\n',
}


class InstallServerTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        work = Path(work.name).resolve()
        self.project, self.folder, self.staging = work / "project", work / "server" / "muster", work / "tmp"
        for d in (self.project, self.staging, work / "tools"):
            d.mkdir()
        for name in ("install-server.sh", "setup.sh", "update.sh", "serve.sh", "compose.yaml"):
            shutil.copy(ROOT / name, self.project / name)
        (self.project / ".env").write_text("MUSTER_PROXY_KEY=abc123\n")
        for name, body in STUBS.items():
            tool = work / "tools" / name
            tool.write_text("#!/bin/sh\n" + body)
            tool.chmod(0o755)
        # macOS mktemp -d ignores TMPDIR, so a stand-in keeps the staging folder where we can look.
        tool = work / "tools" / "mktemp"
        tool.write_text('#!/bin/sh\ncase "$*" in -d) exec /usr/bin/mktemp -d "%s/s.XXXXXX";; '
                        '*) exec /usr/bin/mktemp "$@";; esac\n' % self.staging)
        tool.chmod(0o755)
        self.calls = work / "calls"
        self.env = {"PATH": "%s:/usr/bin:/bin:/usr/sbin" % (work / "tools"), "CALLS": str(self.calls),
                    "FAIL": "none"}

    def install(self, *args):
        return subprocess.run(["/bin/sh", str(self.project / "install-server.sh"), *args],
                              env=self.env, capture_output=True, text=True)

    def made(self, kind=("docker", "tailscale")):
        lines = self.calls.read_text().splitlines() if self.calls.exists() else []
        return [c for c in lines if c.split()[0] in kind]

    def test_installs_signs_in_starts_and_serves(self):
        done = self.install("me@box", str(self.folder), "someone")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()),
                         [".env", "compose.yaml", "serve.sh", "update.sh"])
        self.assertEqual(stat.S_IMODE((self.folder / ".env").stat().st_mode), 0o600)
        self.assertEqual(self.made(), ["docker login ghcr.io -u someone", "docker compose -p muster pull",
                                       "docker compose -p muster up -d",
                                       "tailscale serve --bg --https=8443 http://127.0.0.1:8787/abc123"])
        self.assertEqual(self.made(("sudo",)), ["sudo"])  # one password prompt for sudo
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_sends_no_mac_file_labels(self):
        # A Linux server's tar warns about each one.
        subprocess.run(["/usr/bin/xattr", "-w", "com.example.label", "x", str(self.project / ".env")], check=True)
        sent = self.project.parent / "sent.tar"
        tool = self.project.parent / "tools" / "tar"
        tool.write_text('#!/bin/sh\ncase "$*" in *-cf*) /usr/bin/tar "$@" | tee "%s";; '
                        '*) exec /usr/bin/tar "$@";; esac\n' % sent)
        tool.chmod(0o755)
        done = self.install("me@box", str(self.folder))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"MUSTER_PROXY_KEY", sent.read_bytes())
        self.assertNotIn(b"com.example.label", sent.read_bytes())

    def test_a_public_image_needs_no_sign_in(self):
        done = self.install("me@box", str(self.folder))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.made()[0], "docker compose -p muster pull")

    def test_a_refused_sign_in_stops_and_leaves_no_copy_of_the_settings(self):
        self.env["FAIL"] = "login"
        done = self.install("me@box", str(self.folder), "someone")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.made(), ["docker login ghcr.io -u someone"])
        self.assertIn("starts ghp_", done.stderr)  # says which token to use
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_new_tailscale_and_existing_directory(self):
        self.folder.parent.mkdir()
        result = self.install("--new", "me@box", str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("docker compose -p muster up -d", self.made())
        (self.folder / ".env").write_text("existing")
        self.assertNotEqual(self.install("--new", "me@box", str(self.folder)).returncode, 0)
        self.assertEqual((self.folder / ".env").read_text(), "existing")

    def test_new_refuses_existing_volume_or_container(self):
        self.folder.parent.mkdir()
        for command, output in (("volume", "muster_muster-data"), ("ps", "container")):
            docker = self.project.parent / "tools" / "docker"
            docker.write_text('#!/bin/sh\nif [ "$1" = %s ]; then echo %s; fi\n' % (command, output))
            result = self.install("--new", "me@box", str(self.folder))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Existing Muster project", result.stderr)
            self.assertFalse(self.folder.exists())

    def test_private_build_uses_only_committed_build_files(self):
        self.source_install("MUSTER_ADMIN_HASH=example")
        self.assertEqual(self.made()[-1], "docker compose -p muster-private -f compose.private.yaml up -d --build")
        self.assertFalse(self.made(("tailscale",)))

    @unittest.skipUnless(os.name == "posix", "requires /bin/sh and Unix file permissions")
    def test_tailscale_source_with_dashboard_password(self):
        self.source_install("MUSTER_IMAGE=muster:local\nMUSTER_PROXY_KEY=example\n"
                            "MUSTER_OWNER=you@example.com\nMUSTER_ADMIN_HASH=example")
        self.assertIn("docker compose -p muster up -d", self.made())
        self.assertEqual(len(self.made(("tailscale",))), 1)

    def test_tailscale_source_install(self):
        self.source_install("MUSTER_IMAGE=muster:local\nMUSTER_PROXY_KEY=example")
        self.assertEqual(self.made()[-3:-1], ["docker build --tag muster:local .", "docker compose -p muster up -d"])
        self.assertEqual(len(self.made(("tailscale",))), 1)

    def source_install(self, config):
        self.folder.parent.mkdir()
        (self.project / ".env").write_text(config + "\n")
        for name in ("hub", "agent", "web"):
            (self.project / name).mkdir()
            (self.project / name / "example").write_text("committed")
        for name in ("LICENSE", "Dockerfile", ".dockerignore", "compose.private.yaml", "VERSION"):
            (self.project / name).write_text("example")
        for args in (["init", "-q"], ["add", "LICENSE", "Dockerfile", ".dockerignore", "compose.private.yaml",
                                      "VERSION", "agent", "web", "hub"],
                     ["-c", "user.name=Example", "-c", "user.email=you@example.com", "-c", "commit.gpgsign=false",
                      "commit", "-qm", "test"]):
            subprocess.run(["git", *args], cwd=self.project, check=True)
        (self.project / "hub/example").write_text("uncommitted")
        result = self.install("--new", "me@box", str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.folder / "hub/example").read_text(), "committed")
        self.assertEqual(stat.S_IMODE((self.folder / ".env").stat().st_mode), 0o600)
        self.assertFalse((self.folder / ".git").exists())

    def test_refuses_before_connecting(self):
        for args, env in ((("me@box",), "MUSTER_PROXY_KEY=abc\n"),
                          (("me@box", "relative/folder"), "MUSTER_PROXY_KEY=abc\n"),
                          (("me@box", "/opt/it's"), "MUSTER_PROXY_KEY=abc\n"),
                          (("me@box", "/opt/muster", "a b"), "MUSTER_PROXY_KEY=abc\n"),
                          (("me@box", "/opt/muster"), "MUSTER_PROXY_KEY=\n")):
            with self.subTest(args=args, env=env):
                (self.project / ".env").write_text(env)
                done = self.install(*args)
                self.assertNotEqual(done.returncode, 0)
                self.assertTrue(done.stderr.strip())
                self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
