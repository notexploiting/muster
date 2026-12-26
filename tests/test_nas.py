import contextlib, io, os, tempfile, time, unittest
from pathlib import Path

from hub import nas, server
from hub.storage import Store

STAT = "cpu  %d 0 %d %d %d 0 0 0 0 0\ncpu0 1 0 1 1 0 0 0 0 0 0\ncpu1 1 0 1 1 0 0 0 0 0 0\nintr 5\n"
MEMINFO = """MemTotal:        6000 kB
MemFree:          500 kB
MemAvailable:    1500 kB
Cached:           700 kB
SwapTotal:       2000 kB
SwapFree:        1600 kB
"""
NET = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop
    lo:  999 1 0 0 0 0 0 0  999 1 0 0 0 0 0 0
  eth0: %d 1 0 0 0 0 0 0 %d 1 0 0 0 0 0 0
docker0:    5 1 0 0 0 0 0 0    5 1 0 0 0 0 0 0
vethab1:    5 1 0 0 0 0 0 0    5 1 0 0 0 0 0 0
br-12ab:    5 1 0 0 0 0 0 0    5 1 0 0 0 0 0 0
"""
CPUINFO = "".join("processor\t: %d\nmodel name\t: Example Processor\nphysical id\t: 0\ncore id\t\t: %d\n\n"
                  % (i, i) for i in range(2))


def write(root, name, text):
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@unittest.skipUnless(hasattr(os, "statvfs"), "the NAS collector needs a Unix system")
class NasTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def collector(self):
        r = self.root
        return nas.NasCollector(proc=str(r / "proc"), net_dev=str(r / "net_dev"), hwmon=str(r / "hwmon"),
                                volume=str(r / "volume"), version_file=str(r / "VERSION"))

    def sensors(self):
        write(self.root, "hwmon/hwmon0/name", "coretemp\n")
        write(self.root, "hwmon/hwmon0/temp1_input", "41000\n")
        write(self.root, "hwmon/hwmon0/temp2_input", "45000\n")
        write(self.root, "hwmon/hwmon0/temp3_input", "garbage\n")
        write(self.root, "hwmon/hwmon1/name", "other\n")
        write(self.root, "hwmon/hwmon1/temp1_input", "90000\n")

    def test_cpu_times(self):
        self.assertEqual(nas.cpu_times("cpu  10 2 5 100 20 1 4 0 0 0\n"), (12, 10, 120))

    def test_cpu_percent(self):
        self.assertEqual(nas.cpu_percent((10, 5, 85), (40, 15, 145)),
                         {"user": 30.0, "system": 10.0, "busy": 40.0})
        self.assertIsNone(nas.cpu_percent((1, 1, 1), (1, 1, 1)))

    def test_meminfo(self):
        self.assertEqual(nas.parse_meminfo(MEMINFO), {
            "total": 6000 * 1024, "used": 4500 * 1024, "free_pct": 25, "cached": 700 * 1024,
            "swap_total": 2000 * 1024, "swap_used": 400 * 1024})

    def test_net_dev(self):
        last = {}
        first = nas.parse_net_dev(NET % (1000, 2000), 10.0, last)
        self.assertEqual([(r["device"], r["down"], r["ip"]) for r in first], [("eth0", None, None)])
        second = nas.parse_net_dev(NET % (6000, 3000), 15.0, last)[0]
        self.assertEqual((second["down"], second["up"], second["received"], second["sent"]),
                         (1000.0, 200.0, 6000, 3000))

    def test_temps(self):
        self.sensors()
        write(self.root, "hwmon/hwmon0/temp1_label", "Core 0\n")
        self.assertEqual(nas.read_temps(str(self.root / "hwmon")),
                         {"chip_max": 45.0, "chip_avg": 43.0, "ssd": None, "warning": False,
                          "sensors": [["Core 0", 41.0], ["coretemp temp2", 45.0], ["other temp1", 90.0]]})
        self.assertIsNone(nas.read_temps(str(self.root / "nothing")))

    def test_temps_without_chip_sensors(self):
        write(self.root, "hwmon/hwmon1/name", "other\n")
        write(self.root, "hwmon/hwmon1/temp1_input", "90000\n")
        self.assertEqual(nas.read_temps(str(self.root / "hwmon")),
                         {"chip_max": None, "chip_avg": None, "ssd": None, "warning": False,
                          "sensors": [["other temp1", 90.0]]})

    def test_temps_counts_symlinked_input_once(self):
        self.sensors()
        hwmon = self.root / "hwmon/hwmon0"
        (hwmon / "device").mkdir()
        (hwmon / "device/name").symlink_to("../name")
        (hwmon / "device/temp1_input").symlink_to("../temp1_input")
        got = nas.read_temps(str(self.root / "hwmon"))
        self.assertEqual(got["chip_avg"], 43.0)
        self.assertEqual(got["sensors"], [["coretemp temp1", 41.0], ["coretemp temp2", 45.0], ["other temp1", 90.0]])

    def test_report(self):
        self.sensors()
        write(self.root, "proc/stat", STAT % (10, 5, 80, 5))
        write(self.root, "proc/meminfo", MEMINFO)
        write(self.root, "proc/loadavg", "0.50 0.25 0.10 1/100 5\n")
        write(self.root, "proc/uptime", "1000.5 10\n")
        write(self.root, "proc/cpuinfo", CPUINFO)
        write(self.root, "proc/sys/kernel/osrelease", "4.4.302+\n")
        write(self.root, "proc/sys/kernel/syno_hw_version", "Demo Server\n")
        write(self.root, "VERSION", 'majorversion="7"\nproductversion="7.2.1"\nbuildnumber="69057"\n')
        write(self.root, "net_dev", NET % (1, 2))
        (self.root / "volume").mkdir()
        collector = self.collector()
        first = collector.report()
        self.assertEqual(first["v"], 1)
        self.assertNotIn("cpu", first["fast"])  # a rate needs two readings
        write(self.root, "proc/stat", STAT % (40, 15, 140, 5))
        got = collector.report()
        self.assertEqual(got["fast"]["cpu"], {"user": 30.0, "system": 10.0, "busy": 40.0,
                                              "load": [0.5, 0.25, 0.1], "cores": 2})
        self.assertAlmostEqual(got["fast"]["uptime"]["boot"], got["fast"]["at"] - 1000.5, delta=2)
        self.assertEqual(got["fast"]["temps"]["chip_max"], 45.0)
        self.assertEqual(got["fast"]["network"][0]["device"], "eth0")
        self.assertGreater(got["slow"]["disk"]["total"], 0)
        hardware = got["hardware"]["hardware"]
        self.assertEqual((hardware["product"], hardware["chip"], hardware["cores"], hardware["threads"]),
                         ("Demo Server", "Example Processor", 2, 2))
        self.assertEqual((hardware["memory"], hardware["kernel"], hardware["os"]),
                         (6000 * 1024, "Linux 4.4.302+", "DSM 7.2.1-69057"))

    def test_serial(self):
        self.assertIsNone(self.collector().serial())
        write(self.root, "proc/sys/kernel/syno_serial", "NASSERIAL001\n")
        write(self.root, "proc/cpuinfo", CPUINFO)
        write(self.root, "proc/meminfo", MEMINFO)
        collector = self.collector()
        self.assertEqual(collector.serial(), "NASSERIAL001")
        self.assertNotIn("NASSERIAL001", str(collector.report()))

    def test_missing_sources(self):
        got = self.collector().report()
        self.assertEqual(sorted(got), ["fast", "v"])
        self.assertEqual(list(got["fast"]), ["at"])

    def test_loop_survives_failures_and_logs_once(self):
        store = Store(str(self.root / "muster.db"))
        store.ensure_nas("NAS")
        outcomes = [OSError("x"), OSError("x"), {"v": 1, "fast": {"cpu": {"busy": 9}}}]

        class Collector:
            def report(self):
                if not outcomes:
                    raise KeyboardInterrupt
                got = outcomes.pop(0)
                if isinstance(got, Exception):
                    raise got
                return got

        out = io.StringIO()
        with self.assertRaises(KeyboardInterrupt), contextlib.redirect_stdout(out):
            server.nas_loop(store, Collector(), sleep=lambda s: None)
        self.assertEqual(out.getvalue().count("NAS reading failed"), 1)
        self.assertEqual(store.devices({})[0]["status"], "online")

    def test_loop_adds_the_speed_result(self):
        store = Store(str(self.root / "muster.db"))
        store.ensure_nas("NAS")
        section = {"at": time.time(), "failed": time.time(), "result": None}
        for found, stored in ((None, None), (section, section)):
            reports = [{"v": 1, "fast": {}}]

            class Collector:
                def report(self):
                    if not reports:
                        raise KeyboardInterrupt
                    return reports.pop()

            class Tester:
                def section(self):
                    return found

            with self.assertRaises(KeyboardInterrupt):
                server.nas_loop(store, Collector(), sleep=lambda s: None, speed=Tester())
            self.assertEqual(store.devices({})[0]["sections"].get("speed"), stored)


if __name__ == "__main__":
    unittest.main()
