import contextlib, io, json, subprocess, tempfile, unittest
from pathlib import Path

from agent import speed

# From a real `networkQuality -c` run on macOS 27, cut to harmless keys.
SAMPLE = {"base_rtt": 8.76636791229248, "dl_bytes_transferred": 102609528, "dl_flows": 16,
          "dl_throughput": 72437320, "responsiveness": 141.5491180419922,
          "ul_bytes_transferred": 126877696, "ul_flows": 12, "ul_throughput": 65095188}


def sample(**change):
    return json.dumps(dict(SAMPLE, **change), indent=2)


class ParseTest(unittest.TestCase):
    def test_parse(self):
        text = sample(dl_throughput=94_000_000, ul_throughput=11_000_000, base_rtt=18.4)
        self.assertEqual(speed.parse_network_quality(text),
                         {"down": 94.0, "up": 11.0, "ping": 18.4, "server": None})

    def test_parse_without_latency(self):
        found = speed.parse_network_quality('{"dl_throughput": 5000000, "ul_throughput": 1000000}')
        self.assertEqual(found, {"down": 5.0, "up": 1.0, "ping": None, "server": None})

    def test_parse_refuses_a_failed_run(self):
        for text in ("", "{}", "[]", '{"dl_throughput": 0, "ul_throughput": 5}', '{"error_code": -1009}',
                     '{"dl_throughput": "9", "ul_throughput": 5}'):
            with self.assertRaises(ValueError, msg=text):
                speed.parse_network_quality(text)


class HotspotTest(unittest.TestCase):
    def test_parse_hotspot(self):
        hot = "Destination Gateway Flags Netif Expire\ndefault 172.20.10.1 UGScg en0\n"
        vpn = "default link#20 UCSg utun4\ndefault 172.20.10.1 UGScIg en0\n"
        home = "default 192.0.2.1 UGScg en0\ndefault 172.20.10.1 UGScIg en5\n"
        self.assertEqual([speed.parse_hotspot(t) for t in (hot, vpn, home, "")], [True, True, False, False])


class VpnHotspotTest(unittest.TestCase):
    def test_other_kinds_of_vpn_over_a_hotspot(self):
        for first in ("default link#21 UCSg ipsec0", "default 192.0.2.3 UGSc ppp0",
                      "default link#9 UCSg tun0", "default link#9 UCSg tap0", "default link#9 UCSg gif0"):
            self.assertTrue(speed.parse_hotspot(first + "\ndefault 172.20.10.1 UGScIg en0\n"), first)


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "speed.json"
        self.now = 1_000_000.0
        self.calls, self.error, self.blocked = [], None, False
        self.tester = self.make()

    def make(self, **kwargs):
        kwargs.setdefault("blocked", lambda: self.blocked)
        return speed.SpeedTester(self.path, self.measure, clock=lambda: self.now, **kwargs)

    def measure(self):
        self.calls.append(self.now)
        if self.error:
            raise self.error
        return {"down": float(len(self.calls)), "up": 2.0, "ping": 3.0, "server": None, "url": "dropped"}

    def run_for(self, seconds, tester=None):
        """Step every 30 s, as the program does. Returns the times of new tests, from now."""
        start, before = self.now, len(self.calls)
        tester = tester or self.tester
        while self.now <= start + seconds:
            with contextlib.redirect_stdout(io.StringIO()):
                tester.step()
            self.now += 30
        self.now -= 30
        return [t - start for t in self.calls[before:]]

    def test_first_test_waits_three_minutes(self):
        self.assertIsNone(self.tester.section())
        self.assertEqual(self.run_for(150), [])
        self.now += 30
        self.assertEqual(self.run_for(0), [0])
        self.assertEqual(self.tester.section(), {
            "at": self.now, "failed": None,
            "result": {"t": self.now, "down": 1.0, "up": 2.0, "ping": 3.0, "server": None}})

    def test_every_six_hours(self):
        self.run_for(180)
        self.assertEqual(self.run_for(21570), [])
        self.now += 30
        self.assertEqual(self.run_for(0), [0])

    def test_failure_retries_hourly_and_keeps_last_good(self):
        self.run_for(180)
        first = self.tester.section()["result"]
        self.error = OSError("down")
        self.now += 30
        times = self.run_for(21600 + 2 * 3600)
        self.assertEqual([b - a for a, b in zip(times, times[1:])], [3600, 3600])
        section = self.tester.section()
        self.assertEqual(section["result"], first)
        self.assertEqual((section["at"], section["failed"]), (self.calls[-1], self.calls[-1]))

    def test_restart_does_not_test_again(self):
        self.run_for(180)
        again = self.make()
        self.assertEqual(again.section(), self.tester.section())
        self.assertEqual(self.run_for(3600, again), [])

    def test_attempt_is_saved_before_measuring(self):
        seen = []

        def measure():
            seen.append(json.loads(self.path.read_text())["attempt"])
            raise OSError("cut off")

        self.tester = speed.SpeedTester(self.path, measure, clock=lambda: self.now)
        self.run_for(180)
        self.assertEqual(seen, [self.now])

    def test_due_after_wake_waits_three_minutes(self):
        self.run_for(180)
        self.now += 8 * 3600
        self.assertEqual(self.run_for(180), [180])

    def test_clock_set_back(self):
        self.run_for(180)
        self.now -= 2 * 86400
        self.assertEqual(self.run_for(180, self.make()), [180])

    def test_blocked_waits_an_hour(self):
        self.blocked = True
        self.assertEqual(self.run_for(180), [])
        self.assertIsNone(self.tester.section())
        self.blocked = False
        self.now += 30
        self.assertEqual(self.run_for(3600), [3570])

    def test_bad_state_file(self):
        for text in ("", "x", "[]", '{"attempt": "a"}', '{"attempt": 1, "result": 5}'):
            self.path.write_text(text)
            tester = self.make()
            self.assertIsNone(tester.section(), text)
            self.now += 30
            self.assertEqual(self.run_for(180, tester), [180], text)

    def test_errors_do_not_escape(self):
        for error in (OSError("x"), ValueError("x"), subprocess.TimeoutExpired("x", 1)):
            self.error = error
            self.assertEqual(len(self.run_for(3600)), 1)
            self.now += 30

        def broken():
            raise OSError("no netstat")

        self.path.unlink()
        self.assertEqual(self.run_for(180, self.make(blocked=broken)), [])

    def test_unwritable_state_is_not_fatal(self):
        self.path = self.path / "missing" / "speed.json"
        self.assertEqual(self.run_for(180, self.make()), [180])


if __name__ == "__main__":
    unittest.main()
