import contextlib, io, json, subprocess, tempfile, unittest
from pathlib import Path

from hub import speedtest

BIN = "/bin/sh"  # stands in for a binary that exists; `run` is always faked
BASE = [BIN, "--json", "--secure", "--no-icmp", "--duration", "10"]
CITY = {"name": "Test City", "url": "https://speed.example.com/"}
TOWN = {"name": "Other (West) Town", "url": "https://other.example.com/backend"}
LIST = ("3: Other (West) Town (https://other.example.com/backend) \n"
        "7: Test City (https://speed.example.com/) [Sponsor: Someone (Ltd)]\n"
        "not a server line\n")


def result(server=CITY, down=94.0):
    return json.dumps([{"server": server, "client": {"ip": "203.0.113.9", "org": "Example ISP"},
                        "ping": 18.4, "download": down, "upload": 11.0}])


class Run:
    """Stands in for subprocess.run. Each outcome is output text, an exit status or an error."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls, self.timeouts, self.took = list(outcomes), [], [], 0
        self.now = 0

    def __call__(self, args, timeout=None, **kwargs):
        self.calls.append(args)
        self.timeouts.append(timeout)
        self.now += self.took
        got = self.outcomes.pop(0)
        if isinstance(got, Exception):
            raise got
        if isinstance(got, int):
            return subprocess.CompletedProcess(args, got, "secret output", "secret output")
        return subprocess.CompletedProcess(args, 0, got, "")


class ParseTest(unittest.TestCase):
    def test_report_keeps_no_client_data(self):
        self.assertEqual(speedtest.parse_report(result()), {
            "down": 94.0, "up": 11.0, "ping": 18.4, "server": "Test City",
            "url": "https://speed.example.com/"})

    def test_empty_or_odd_report_refused(self):
        for text in ("", "[]", "null", "{}", '["x"]', '[{"download": 0, "upload": 0}]', '[{"upload": 1}]'):
            with self.assertRaises(ValueError, msg=text):
                speedtest.parse_report(text)

    def test_list_as_the_tool_prints_it(self):
        # Copied from librespeed-cli 1.0.15: two spaces come before the sponsor.
        line = ("93: Chicago, USA (Sharktech) (https://chispeed.sharktech.net)  "
                "[Sponsor: Sharktech @ https://sharktech.net]\n")
        self.assertEqual(speedtest.parse_list(line),
                         [(93, "Chicago, USA (Sharktech)", "https://chispeed.sharktech.net")])

    def test_list(self):
        self.assertEqual(speedtest.parse_list(LIST), [
            (3, "Other (West) Town", "https://other.example.com/backend"),
            (7, "Test City", "https://speed.example.com/")])


class LibrespeedTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.memory = self.data / "speed-server.json"
        quiet = contextlib.redirect_stdout(io.StringIO())  # the notes about switching servers
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def tool(self, run, **kwargs):
        return speedtest.Librespeed(self.memory, run=run, binary=BIN, clock=lambda: run.now, **kwargs)

    def remembered(self):
        return json.loads(self.memory.read_text())

    def test_first_run_picks_and_remembers_a_server(self):
        run = Run(result())
        self.assertEqual(self.tool(run).measure()["down"], 94.0)
        self.assertEqual(run.calls, [BASE])
        self.assertEqual(self.remembered(), CITY)

    def test_next_run_uses_the_same_server(self):
        run = Run(result(), LIST, result())
        self.tool(run).measure()
        self.tool(run).measure()
        self.assertEqual(run.calls[1:], [[BIN, "--list", "--secure"], BASE + ["--server", "7"]])

    def test_another_server_only_if_the_remembered_one_fails(self):
        gone = LIST.replace("Test City", "Renamed")
        for outcomes in ((LIST, 1, result(TOWN)), (gone, result(TOWN)), (1, result(TOWN)),
                         (LIST, subprocess.TimeoutExpired("x", 1), result(TOWN))):
            self.memory.write_text(json.dumps(CITY))
            run = Run(*outcomes)
            self.assertEqual(self.tool(run).measure()["server"], TOWN["name"])
            self.assertEqual(run.calls[-1], BASE)
            self.assertEqual(self.remembered(), TOWN)

    def test_all_failing_keeps_the_memory(self):
        self.memory.write_text(json.dumps(CITY))
        with self.assertRaises(RuntimeError) as caught:
            self.tool(Run(1, 1)).measure()
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(self.remembered(), CITY)

    def test_bad_memory_file(self):
        for text in ("x", "[]", '{"name": 1}'):
            self.memory.write_text(text)
            run = Run(result())
            self.tool(run).measure()
            self.assertEqual(run.calls, [BASE], text)

    def test_configured_server_has_no_fallback(self):
        run = Run(1)
        with self.assertRaises(RuntimeError):
            self.tool(run, server_id=7).measure()
        self.assertEqual(run.calls, [BASE + ["--server", "7"]])

    def test_nothing_is_shared_or_sent_as_telemetry(self):
        run = Run(LIST, 1, result())
        self.memory.write_text(json.dumps(CITY))
        self.tool(run).measure()
        self.assertEqual([a for call in run.calls for a in call if a.startswith(("--share", "--telemetry"))], [])

    def test_one_time_limit_for_all_calls(self):
        self.memory.write_text(json.dumps(CITY))
        run = Run(LIST, subprocess.TimeoutExpired("x", 1), result())
        run.took = 50
        self.tool(run).measure()
        self.assertEqual(len(run.timeouts), 3)
        for used, timeout in zip((0, 50, 100), run.timeouts):
            self.assertLessEqual(timeout, 120 - used)
            self.assertGreater(timeout, 0)
        late = Run(LIST, 1, result())
        late.took = 70
        with self.assertRaises(RuntimeError):
            self.tool(late).measure()
        self.assertEqual(len(late.calls), 2)


class MakeTesterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)

    def make(self, binary=BIN, **env):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tester = speedtest.make_tester(self.data, env, binary=binary)
        return tester, out.getvalue()

    def test_interval_setting(self):
        for value, seconds, noted in ((None, 21600, False), ("", 21600, False), ("12", 43200, False),
                                      ("abc", 21600, True), ("-1", 21600, True)):
            tester, out = self.make(**({} if value is None else {"MUSTER_SPEEDTEST_HOURS": value}))
            self.assertEqual((tester.interval, bool(out)), (seconds, noted), value)
            self.assertEqual(tester.path, self.data / "speed.json")
        self.assertIsNone(self.make(MUSTER_SPEEDTEST_HOURS="0")[0])

    def test_server_setting(self):
        tool = self.make(MUSTER_SPEEDTEST_SERVER="7")[0].measure.__self__
        self.assertEqual((tool.server_id, tool.memory), (7, self.data / "speed-server.json"))
        tester, out = self.make(MUSTER_SPEEDTEST_SERVER="--share")
        self.assertIsNone(tester.measure.__self__.server_id)
        self.assertIn("MUSTER_SPEEDTEST_SERVER", out)

    def test_without_the_tool(self):
        self.assertIsNone(self.make(binary="/no/such/tool")[0])


if __name__ == "__main__":
    unittest.main()
