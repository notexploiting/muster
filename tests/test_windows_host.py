import io, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

from agent import enrol, main
from agent.windows import host
from agent.windows.helper import Helper
from agent.windows.log import LogFile

ROOT = Path(__file__).resolve().parent.parent


def answers(text):
    return lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=text)


class SerialTest(unittest.TestCase):
    def test_serial_number(self):
        self.assertEqual(host.serial_number(run=answers("PF2ABC12\r\n")), "PF2ABC12")

    def test_serial_placeholders(self):
        for text in ("0123456789", "123456789", "1234567890", "12345678", "00000000", "XXXXXXXX", "xxxxXXXX",
                     "Default string", "To be filled by O.E.M.", ""):
            self.assertIsNone(host.serial_number(run=answers(text + "\r\n")), text)

        def broken(*a, **k):
            raise subprocess.TimeoutExpired("powershell", 30)
        self.assertIsNone(host.serial_number(run=broken))


class PowerShellEnvironmentTest(unittest.TestCase):
    """PowerShell 7 passes its module folders on to what it starts. Windows PowerShell, started
    from there through Python, would then fail to load its own commands."""

    def test_serial_is_read_without_inherited_module_folders(self):
        seen = []

        def run(*args, **kwargs):
            seen.append(kwargs["env"])
            return subprocess.CompletedProcess(args, 0, stdout="PF2ABC12\n")
        with mock.patch.dict(os.environ, {"PSModulePath": "elsewhere", "KEPT": "yes"}):
            self.assertEqual(host.serial_number(run=run), "PF2ABC12")
        self.assertNotIn("PSMODULEPATH", [name.upper() for name in seen[0]])
        self.assertEqual(seen[0]["KEPT"], "yes")

    def test_helper_starts_without_inherited_module_folders(self):
        code = ("import json, os; print(json.dumps({'found': [n for n in os.environ if n.upper() == 'PSMODULEPATH']}), "
                "flush=True); import time; time.sleep(30)")
        with mock.patch.dict(os.environ, {"PSModulePath": "elsewhere"}):
            helper = Helper([sys.executable, "-c", code])
            self.addCleanup(helper.close)
            once = Helper([sys.executable, "-c", code.split(", flush")[0] + ")"]).once("x")
            end, got = time.time() + 15, None
            while got is None and time.time() < end:
                got = helper.latest()
                time.sleep(0.05)
        self.assertEqual((got, once), ({"found": []}, {"found": []}))


class SharedAgentTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def test_windows_needs_no_mac_readers(self):
        code = ("import sys; sys.modules['agent.readers'] = None; from pathlib import Path; "
                "from agent import main; print([p[0] for p in main.parts(Path('.'), 'win32')])")
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip(), "['fast', 'slow', 'hardware']", done.stderr)

    def test_removed_on_windows_only_writes_marker(self):
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(subprocess, "run") as run, \
                mock.patch.object(main, "installed", return_value=True), mock.patch("sys.stdout", io.StringIO()):
            main.disable(self.home)
        run.assert_not_called()
        self.assertTrue((self.home / "removed").exists())

    def test_windows_output_goes_to_the_log(self):
        with mock.patch("sys.stdout", None), mock.patch("sys.stderr", None):
            main.open_log(self.home, "win32")
            print("hello", flush=True)
            sys.stderr.write("trouble\n")
            sys.stdout.close()
        self.assertEqual((self.home / "agent.log").read_text(), "hello\ntrouble\n")

    def test_mac_output_stays_where_launchd_put_it(self):
        before = sys.stdout
        main.open_log(self.home, "darwin")
        self.assertIs(sys.stdout, before)
        self.assertFalse((self.home / "agent.log").exists())

    def test_log_is_limited(self):
        log = LogFile(self.home / "agent.log", limit=100)
        for i in range(30):
            log.write("line %02d ........\n" % i)
        log.write("x" * 500)
        log.flush()
        log.close()
        self.assertTrue((self.home / "agent.log.old").exists())
        self.assertLessEqual(len((self.home / "agent.log").read_text()), 100)

    def test_enrol_sends_platform(self):
        calls = []

        def post(url, body, token=None, timeout=10):
            calls.append(body)
            return 200, {"device_id": "d1", "token": "t1"}
        enrol.enrol("https://hub", "CODE", self.home, "PC", post=post, platform="windows")
        self.assertEqual(calls[0], {"code": "CODE", "name": "PC", "platform": "windows"})

    def test_enrol_command_names_this_platform(self):
        for system, platform, serial in (("win32", "windows", "PF2ABC12"), ("darwin", "mac", "C02TEST00001")):
            with mock.patch.object(sys, "platform", system), mock.patch.object(enrol, "enrol") as call, \
                    mock.patch.object(enrol, "computer_name", return_value="Name"), \
                    mock.patch.object(enrol, "serial_number", return_value="C02TEST00001"), \
                    mock.patch.object(host, "serial_number", return_value="PF2ABC12"):
                enrol.main(["https://hub", "CODE", "--home", str(self.home)])
            call.assert_called_once_with("https://hub", "CODE", str(self.home), "Name", serial, platform=platform)


if __name__ == "__main__":
    unittest.main()
