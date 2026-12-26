import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path

from agent.windows.helper import Helper

# A stand-in for helper.ps1: it logs each start, writes its argument's lines, then waits or exits.
STAND_IN = """
import sys, time
open(sys.argv[1], "a").write("start\\n")
for line in sys.argv[2].split("|"):
    sys.stdout.buffer.write(line.encode("utf-8") + b"\\n")
sys.stdout.flush()
time.sleep(float(sys.argv[3]))
"""


class HelperTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.starts = Path(temp.name) / "starts"
        self.now = 0

    def helper(self, lines, stay=30):
        helper = Helper([sys.executable, "-c", STAND_IN, str(self.starts), lines, str(stay)],
                        clock=lambda: self.now)
        self.addCleanup(helper.close)
        return helper

    def started(self):
        return self.starts.read_text().count("start") if self.starts.exists() else 0

    def wait(self, check):
        end = time.time() + 15
        while time.time() < end:
            got = check()
            if got:
                return got
            time.sleep(0.05)
        self.fail("nothing arrived")

    def test_good_line(self):
        helper = self.helper('{"at": 1}')
        self.assertEqual(self.wait(helper.latest), {"at": 1})
        self.assertEqual(self.started(), 1)

    def test_stale_helper_is_replaced(self):
        helper = self.helper('{"at": 1}')
        self.wait(helper.latest)
        self.now = 31
        self.assertIsNone(helper.latest())
        self.wait(lambda: self.started() == 2)

    def test_slow_first_line_is_given_a_minute(self):
        helper = self.helper("")
        helper.latest()
        self.wait(lambda: self.started() == 1)
        self.now = 59
        helper.latest()
        time.sleep(0.5)
        self.assertEqual(self.started(), 1)
        self.now = 61
        helper.latest()
        self.wait(lambda: self.started() == 2)

    def test_broken_line_is_skipped(self):
        helper = self.helper('{"at": 1, "gp|[1]|not json|{"at": 2}')
        self.assertEqual(self.wait(helper.latest), {"at": 2})

    def test_ended_helper_starts_again_but_not_at_once(self):
        helper = self.helper('{"at": 1}', stay=0)
        helper.latest()
        self.wait(lambda: helper.process.poll() is not None)
        self.now = 10
        helper.latest()
        time.sleep(0.5)
        self.assertEqual(self.started(), 1)
        self.now = 31
        helper.latest()
        self.wait(lambda: self.started() == 2)

    def test_names_in_any_language_arrive_intact(self):
        name = "Näytönohjain 网卡"
        helper = self.helper(json.dumps({"name": name}, ensure_ascii=False))
        self.assertEqual(self.wait(helper.latest), {"name": name})

    def test_helper_does_not_hold_the_agent_folder(self):
        # A process whose working folder is inside the agent's folder stops Windows removing it.
        code = "import json, os; print(json.dumps({'in': os.getcwd()}), flush=True); import time; time.sleep(30)"
        helper = Helper([sys.executable, "-c", code], clock=lambda: self.now)
        self.addCleanup(helper.close)
        before = os.getcwd()
        os.chdir(self.starts.parent)
        self.addCleanup(os.chdir, before)
        got = self.wait(helper.latest)
        once = Helper([sys.executable, "-c", "import json, os; print(json.dumps({'in': os.getcwd()}))"]).once("x")
        for where in (got["in"], once["in"]):
            self.assertFalse(os.path.samefile(where, self.starts.parent), where)
        os.chdir(before)  # before the temporary folder is removed

    def test_cannot_start(self):
        helper = Helper([str(self.starts) + "-no-such-program"], clock=lambda: self.now)
        self.assertIsNone(helper.latest())

    def test_once(self):
        helper = self.helper('{"chip": "x"}', stay=0)
        self.assertEqual(helper.once("hardware"), {"chip": "x"})
        failing = Helper([sys.executable, "-c", "raise SystemExit(1)"])
        with self.assertRaises(subprocess.CalledProcessError):
            failing.once("hardware")


@unittest.skipUnless(sys.platform == "win32", "runs helper.ps1")
class RealHelperTest(unittest.TestCase):
    def test_hardware(self):
        got = Helper().once("hardware")
        self.assertTrue(got["chip"])
        self.assertIsInstance(got["graphics"], list)
        self.assertIsInstance(got["drives"], list)
        self.assertNotIn("serial", json.dumps(got).lower())

    def test_samples(self):
        helper = Helper()
        self.addCleanup(helper.close)
        end, got = time.time() + 40, None
        while got is None and time.time() < end:
            got = helper.latest()
            time.sleep(0.5)
        self.assertGreater(got["at"], time.time() - 60)
        if "gpu" in got:  # a virtual build machine may have no graphics counters
            self.assertIsInstance(got["gpu"]["engines"], list)
        self.assertEqual(sorted(got["network"][0]), ["ip", "name", "received", "sent"])

    def test_ends_with_its_parent(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        script = Path(__file__).resolve().parent.parent / "agent" / "windows" / "helper.ps1"
        from agent.windows import POWERSHELL
        done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-File", str(script), "-ParentId", str(gone.pid)], capture_output=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
