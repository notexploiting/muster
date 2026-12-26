import json, os, unittest
from unittest import mock

from agent import readers

TOP = """CPU usage: 50.0% user, 25.0% sys, 25.0% idle
CPU usage: 10.5% user, 4.5% sys, 85.0% idle
"""

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               100.
Pages wired down:                         200.
Pages purgeable:                           50.
File-backed pages:                        400.
Anonymous pages:                          350.
Pages occupied by compressor:             100.
"""

IOREG = '"PerformanceStatistics" = {"Device Utilization %"=42,"In use system memory"=1000,' \
        '"Renderer Utilization %"=40,"Tiler Utilization %"=12,"Alloc system memory"=2000}'

PS = """  5.0  100 /usr/bin/small
 90.0   10 /Applications/Busy.app/Contents/MacOS/Busy App
  1.0 5000 /usr/sbin/large
"""

BATTERY = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=1)	80%; discharging; 3:05 remaining present: true
"""

IFCONFIG = """lo0: flags=8049<UP>
	inet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP>
	inet 192.0.2.10 netmask 0xffffff00
utun4: flags=8051<UP>
	inet 100.64.0.9 --> 100.64.0.9 netmask 0xffffffff
"""
PORTS = "\nHardware Port: Wi-Fi\nDevice: en0\n"


def netstat(got, sent):
    return """Name  Mtu   Network     Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll
en0   1500  <Link#11>   aa:bb:cc:dd:ee:ff     10     0 %d       20     0 %d     0
en0   1500  192.0.2     192.0.2.10            10     - %d       20     - %d     -
utun4 1280  <Link#20>                          1     0        500        1     0        700     0
""" % (got, sent, got, sent)


PROFILE = {
    "SPHardwareDataType": [{"machine_name": "Example Laptop", "machine_model": "Demo14,1",
                            "model_number": "DEMO/A", "chip_type": "Apple M2 Pro",
                            "boot_rom_version": "1.2", "serial_number": "SERIAL1",
                            "platform_UUID": "UUID1", "provisioning_UDID": "UDID1"}],
    "SPDisplaysDataType": [{"sppci_cores": "16", "spdisplays_mtlgpufamilysupport": "spdisplays_metal4",
                            "spdisplays_ndrvs": [{"_name": "Panel", "_spdisplays_resolution": "1920 x 1080",
                                                  "spdisplays_main": "spdisplays_yes",
                                                  "_spdisplays_display-serial-number": "SERIAL2"}]}],
    "SPMemoryDataType": [{"dimm_type": "LPDDR5", "dimm_manufacturer": "Hynix"}],
    "SPNVMeDataType": [{"_items": [{"device_model": "SSD", "size_in_bytes": 500, "smart_status": "Verified",
                                    "spnvme_trim_support": "Yes", "device_serial": "SERIAL3",
                                    "volumes": [{"volume_uuid": "UUID2"}]}]}],
    "SPPowerDataType": [{"sppower_battery_model_info": {"sppower_battery_serial_number": "SERIAL4"},
                         "sppower_battery_health_info": {"sppower_battery_cycle_count": 12,
                                                         "sppower_battery_health": "Good",
                                                         "sppower_battery_health_maximum_capacity": "99%"}}],
}
SYSCTL = {"hw.nperflevels": "1", "hw.physicalcpu": "10", "hw.logicalcpu": "10", "hw.memsize": "1024",
          "hw.optional.arm64": "1", "hw.perflevel0.name": "Performance", "hw.perflevel0.physicalcpu": "6",
          "hw.perflevel0.l1icachesize": "1", "hw.perflevel0.l1dcachesize": "2",
          "hw.perflevel0.l2cachesize": "3", "hw.perflevel0.cpusperl2": "3"}


class ReaderTest(unittest.TestCase):
    def test_cpu_uses_last_sample(self):
        self.assertEqual(readers.parse_cpu(TOP), {"user": 10.5, "system": 4.5, "busy": 15.0})

    def test_memory(self):
        got = readers.parse_memory(VM_STAT, 1000 * 16384, 70,
                                   "total = 2048.00M  used = 1024.50M  free = 1.0M")
        page = 16384
        self.assertEqual((got["wired"], got["app"], got["compressed"]), (200 * page, 300 * page, 100 * page))
        self.assertEqual((got["used"], got["cached"], got["unused"]), (600 * page, 450 * page, 100 * page))
        self.assertEqual((got["total"], got["free_pct"]), (1000 * page, 70))
        self.assertEqual((got["swap_total"], got["swap_used"]), (2048 * 2 ** 20, 1024.5 * 2 ** 20))

    def test_gpu(self):
        self.assertEqual(readers.parse_gpu(IOREG),
                         {"busy": 42, "mem": 1000, "renderer": 40, "tiler": 12, "allocated": 2000})

    def test_temps(self):
        got = readers.parse_temps("50.0\tPMU tdie1\nbad\tPMU tdie3\nnan\tPMU tdie4\n"
                                  "61.0\tPMU tdie2\n35.5\tNAND CH0 temp\njunk\n",
                                  "Note: No thermal warning level has been recorded\n")
        self.assertEqual(got, {"chip_max": 61.0, "chip_avg": 55.5, "ssd": 35.5, "warning": False,
                               "sensors": [["NAND CH0 temp", 35.5], ["PMU tdie1", 50.0], ["PMU tdie2", 61.0]]})
        self.assertTrue(readers.parse_temps("", "Thermal Warning Level = 1")["warning"])

    def test_clean(self):
        from agent import sensors

        got = sensors.clean([["tdie10", 3], ["tdie2", 5.0], ["tdie2", 4], ["  ", 1], ["x", float("nan")],
                             ["y", True], ["z", "9"], [7, 1], ["short"], "no", ["n" * 80, 1]])
        self.assertEqual(got, [["n" * 64, 1], ["tdie2", 4], ["tdie2", 5.0], ["tdie10", 3]])
        self.assertEqual(sensors.clean("x"), [])
        self.assertEqual(len(sensors.clean([["s%d" % i, 1] for i in range(500)])), 200)
        self.assertEqual(sensors.clean([["s%d" % i, 1] for i in range(500, 0, -1)])[0], ["s1", 1])

    def test_temps_summary_includes_readings_past_sensor_limit(self):
        temps = "".join("%d\tPMU tdie%d\n" % (i, i) for i in range(1, 251))
        got = readers.parse_temps(temps, "No thermal warning level")
        self.assertEqual((got["chip_max"], got["chip_avg"]), (250.0, 125.5))
        self.assertEqual(len(got["sensors"]), 200)
        self.assertEqual(got["sensors"][-1], ["PMU tdie200", 200.0])

    def test_temps_without_chip_sensors(self):
        got = readers.parse_temps("35.0\tgas gauge\n", "No thermal warning level")
        self.assertEqual((got["chip_max"], got["chip_avg"], got["ssd"]), (None, None, None))

    def test_processes(self):
        got = readers.parse_processes(PS)
        self.assertEqual(got["cpu"][0], {"name": "Busy App", "cpu": 90.0, "rss": 10240})
        self.assertEqual([p["name"] for p in got["mem"]], ["large", "small", "Busy App"])

    def test_battery(self):
        self.assertEqual(readers.parse_battery(BATTERY), {"source": "Battery Power", "percent": 80,
                                                          "state": "discharging", "remaining": "3:05 remaining"})
        none = readers.parse_battery("Now drawing from 'AC Power'\n")
        self.assertEqual((none["source"], none["percent"]), ("AC Power", None))

    def test_network_rates(self):
        last = {}
        first = readers.parse_network(IFCONFIG, PORTS, netstat(1000, 2000), 100.0, last)
        self.assertEqual([(r["label"], r["ip"], r["down"]) for r in first],
                         [("Wi-Fi", "192.0.2.10", None), ("Tailscale", "100.64.0.9", None)])
        second = readers.parse_network(IFCONFIG, PORTS, netstat(11000, 4000), 105.0, last)
        self.assertEqual((second[0]["down"], second[0]["up"], second[0]["received"]), (2000.0, 400.0, 11000))

    def test_gpu_errors(self):
        lines = ["[2026-11-28 10:00:00][ERROR] x", "  kIOGPUCommandBufferCallbackErrorOutOfMemory",
                 "  kIOGPUCommandBufferCallbackErrorOutOfMemory", "[2026-11-28 11:00:00] fine"]
        self.assertEqual(readers.parse_gpu_errors(lines), {"2026-11-28 10:00:00"})

    def hardware(self):
        return readers.build_hardware(PROFILE, "Example Laptop (14-inch, 2023)", SYSCTL.__getitem__,
                                      {"macos": "27.0", "build": "26A1", "kernel": "Darwin 27", "arch": "arm64"})

    def test_hardware(self):
        got = self.hardware()
        self.assertEqual((got["product"], got["year"], got["chip"]),
                         ("Example Laptop (14-inch, 2023)", "2023", "Apple M2 Pro"))
        self.assertEqual((got["cores"], got["gpu_cores"], got["metal"], got["neural_cores"], got["bandwidth"]),
                         (10, "16", "Metal 4", 16, 200))
        self.assertEqual(got["clusters"][0]["cores"], 6)
        self.assertEqual(got["drives"], [{"name": "SSD", "size": 500, "smart": "Verified", "trim": "Yes"}])
        self.assertEqual(got["displays"][0]["main"], True)
        self.assertEqual(got["battery"], {"cycles": 12, "condition": "Good", "capacity": "99%"})
        self.assertEqual((got["macos"], got["unified"], got["firmware"]), ("27.0", True, "1.2"))

    def test_hardware_omits_identifiers(self):
        text = json.dumps(self.hardware())
        for secret in ("SERIAL", "UUID", "UDID"):
            self.assertNotIn(secret, text)

    @unittest.skipUnless(hasattr(os, "uname"), "Mac readers")
    def test_hardware_commands_do_not_read_identifiers(self):
        commands = []

        def run(*cmd, timeout=15):
            commands.append(list(cmd))
            name = cmd[0].rsplit("/", 1)[-1]
            if name == "system_profiler":
                return json.dumps(PROFILE)
            if name == "sysctl":
                return SYSCTL[cmd[-1]]
            return '"product-name" = <"Example Desktop (2023)">' if name == "ioreg" else "27.0"

        with mock.patch.object(readers, "run", run):
            self.assertEqual(readers.hardware()["product"], "Example Desktop (2023)")
        profiler = next(c for c in commands if c[0].endswith("system_profiler"))
        self.assertEqual(profiler[profiler.index("-detailLevel") + 1], "mini")  # no serials or UUIDs
        ioreg = next(c for c in commands if c[0].endswith("ioreg"))
        self.assertEqual(ioreg[1:], ["-r", "-d", "1", "-p", "IODeviceTree", "-n", "product"])

    def test_collect_isolates_failure(self):
        def broken():
            raise ValueError("no")
        got = readers.collect({"a": broken, "b": lambda: 2})
        self.assertEqual((got["a"], got["b"]), ({"error": "ValueError"}, 2))
        self.assertGreater(got["at"], 0)

    def test_part_names(self):
        self.assertEqual(sorted(readers.fast_parts("x")),
                         ["battery", "cpu", "gpu", "memory", "network", "temps", "uptime"])
        self.assertEqual(sorted(readers.slow_parts()), ["disk", "errors", "model", "processes"])
        self.assertEqual(list(readers.hardware_parts()), ["hardware"])


if __name__ == "__main__":
    unittest.main()
