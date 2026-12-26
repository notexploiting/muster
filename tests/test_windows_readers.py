import sys, time, unittest
from unittest import mock

from agent.collect import collect
from agent.windows import readers

E = "pid_%d_luid_0x00000000_0x0000%s_phys_0_eng_%d_engtype_3D"
M = "luid_0x00000000_0x0000%s_phys_0"


def engine(adapter, pid, eng, busy):
    return {"Name": E % (pid, adapter, eng), "UtilizationPercentage": busy}


def memory(adapter, dedicated, shared):
    return {"Name": M % adapter, "DedicatedUsage": dedicated, "SharedUsage": shared}


class Helper:
    def __init__(self, latest=None, once=None):
        self.sample, self.answer = latest, once

    def latest(self):
        return self.sample

    def once(self, section):
        return self.answer


class ParseTest(unittest.TestCase):
    def test_cpu(self):
        self.assertEqual(readers.cpu_percent((0, 0, 0), (60, 80, 20)), {"user": 20.0, "system": 20.0, "busy": 40.0})
        self.assertIsNone(readers.cpu_percent((1, 2, 3), (1, 2, 3)))
        self.assertIsNone(readers.cpu_percent(None, (1, 2, 3)))

    def test_memory(self):
        self.assertEqual(readers.parse_memory(16 * 10**9, 4 * 10**9),
                         {"total": 16 * 10**9, "used": 12 * 10**9, "free_pct": 25})

    def test_gpu_adds_processes_and_takes_busiest_engine(self):
        got = readers.parse_gpu([engine("A", 1, 0, 30), engine("A", 2, 0, 25), engine("A", 1, 1, 10)],
                                [memory("A", 1000, 24)])
        self.assertEqual(got, {"busy": 55, "mem": 1024})
        self.assertEqual(readers.parse_gpu([engine("A", 1, 0, 90), engine("A", 2, 0, 90)], [])["busy"], 100)

    def test_gpu_shows_the_busiest_adapter(self):
        engines = [engine("A", 1, 0, 5), engine("B", 1, 0, 70)]
        sizes = [memory("A", 0, 900), memory("B", 500, 1)]
        self.assertEqual(readers.parse_gpu(engines, sizes), {"busy": 70, "mem": 501})
        idle = [engine("A", 1, 0, 0), engine("B", 1, 0, 0)]
        self.assertEqual(readers.parse_gpu(idle, sizes), {"busy": 0, "mem": 900})

    def test_no_gpu_counters(self):
        self.assertIsNone(readers.parse_gpu([], []))
        self.assertIsNone(readers.parse_gpu(None, None))
        self.assertIsNone(readers.parse_gpu([{"Name": "odd", "UtilizationPercentage": 4}], []))

    def test_network_rates(self):
        last = {}
        rows = [{"name": "Wi-Fi", "ip": "192.0.2.5", "received": 1000, "sent": 500},
                {"name": "Tailscale", "ip": "192.0.2.6", "received": 0, "sent": 0}]
        first = readers.parse_network(rows, 100, last)
        self.assertEqual([(r["device"], r["label"], r["down"], r["up"]) for r in first],
                         [("Wi-Fi", "Wi-Fi", None, None), ("Tailscale", "Tailscale", None, None)])
        rows[0].update(received=11000, sent=100)  # a counter that went backwards is not negative traffic
        second = readers.parse_network(rows, 105, last)[0]
        self.assertEqual((second["down"], second["up"], second["received"], second["ip"]),
                         (2000, 0, 11000, "192.0.2.5"))

    def test_battery(self):
        self.assertEqual(readers.parse_battery(1, 255, 128),
                         {"source": "AC Power", "percent": None, "state": None, "remaining": None})
        self.assertIsNone(readers.parse_battery(1, 255, 1)["percent"])
        got = readers.parse_battery(0, 76, 1)
        self.assertEqual((got["source"], got["percent"], got["state"]), ("Battery Power", 76, "discharging"))
        self.assertEqual(readers.parse_battery(1, 76, 8)["state"], "charging")
        self.assertIsNone(readers.parse_battery(255, 255, 255))

    def test_hardware_keeps_only_listed_fields(self):
        raw = {"maker": "ACME", "model": "Book 14", "chip": " Some CPU ", "cores": 4, "threads": 8, "memory": 100,
               "os": "Microsoft Windows 11 Home", "version": "25H2", "build": "26200.1", "arch": "AMD64",
               "graphics": ["GPU one", None], "serial": "SECRET1", "uuid": "SECRET2",
               "drives": [{"name": "Disk", "size": 5, "health": 0, "serial": "SECRET3"}]}
        got = readers.build_hardware(raw)
        self.assertEqual(got, {"platform": "windows", "product": "ACME Book 14", "chip": "Some CPU", "cores": 4,
                               "threads": 8, "memory": 100, "arch": "AMD64", "os": "Windows 11 Home 25H2",
                               "build": "26200.1", "graphics": ["GPU one"], "unified": False,
                               "drives": [{"name": "Disk", "size": 5, "smart": "Healthy"}]})

    def test_hardware_with_little_to_say(self):
        got = readers.build_hardware({"maker": "System manufacturer", "model": "System Product Name",
                                      "drives": None, "graphics": None})
        self.assertEqual((got["product"], got["drives"], got["graphics"], got["os"]), (None, [], [], None))


class PartsTest(unittest.TestCase):
    def test_part_names(self):
        self.assertEqual(sorted(readers.fast_parts(Helper())),
                         ["battery", "cpu", "gpu", "memory", "network", "uptime"])
        self.assertEqual(list(readers.slow_parts()), ["disk"])
        self.assertEqual(list(readers.hardware_parts(Helper())), ["hardware"])

    def test_nothing_to_say_is_left_out(self):
        parts = readers.fast_parts(Helper(latest=None))
        got = collect({name: parts[name] for name in ("gpu", "network")})
        self.assertEqual(list(got), ["at"])

    def test_a_repeated_sample_keeps_its_rates(self):
        helper = Helper({"at": 10, "network": [{"name": "Wi-Fi", "ip": "192.0.2.5", "received": 0, "sent": 0}]})
        network = readers.fast_parts(helper)["network"]
        network()
        helper.sample = {"at": 15, "network": [{"name": "Wi-Fi", "ip": "192.0.2.5", "received": 500, "sent": 0}]}
        self.assertEqual(network()[0]["down"], 100)
        self.assertEqual(network()[0]["down"], 100)

    @unittest.skipUnless(sys.platform == "win32", "calls Windows")
    def test_real_readings(self):
        parts = dict(readers.fast_parts(Helper()), **readers.slow_parts())
        first = collect(parts)
        time.sleep(1)
        got = collect(parts)
        self.assertNotIn("cpu", first)
        self.assertTrue(0 <= got["cpu"]["busy"] <= 100)
        self.assertTrue(0 < got["memory"]["used"] < got["memory"]["total"])
        self.assertTrue(0 < got["disk"]["free"] <= got["disk"]["total"])
        self.assertLess(got["uptime"]["boot"], got["at"])
        if "battery" in got:  # a virtual build machine may report no power status
            self.assertIn(got["battery"]["source"], ("AC Power", "Battery Power", None))


if __name__ == "__main__":
    unittest.main()
