import unittest

from hub.timeline import battery, changes


class TimelineTest(unittest.TestCase):
    def test_health_is_independent_of_charge(self):
        self.assertIsNone(battery({"battery": {"percent": 86}}))
        self.assertEqual(battery({"battery": {"capacity": " 98 %", "cycles": "0"}}), (98, 0))
        self.assertEqual(battery({"battery": {"capacity": 93.5, "cycles": -1}}), (93.5, None))
        self.assertEqual(battery({"battery": {"capacity": "101%", "cycles": 72}}), (None, 72))
        for value in (True, [], {}, "?", float("nan"), "9" * 5000):
            self.assertIsNone(battery({"battery": {"capacity": value, "cycles": value}}))

    def test_partial_readings_and_reordering_are_quiet(self):
        screen = {"name": "Monitor"}
        hardware = {"memory": 8 * 2 ** 30, "displays": [screen, {"name": "Built-in"}],
                    "drives": [{"name": "SSD", "size": 500000000000}], "serial": "private",
                    "battery": {"cycles": 10, "capacity": "99%", "condition": "Good"}}
        baseline, events = changes({}, hardware)
        self.assertEqual(events, [])
        self.assertNotIn("private", str(baseline))
        for report in ({"displays": [None], "memory": False, "drives": [{}]},
                       {"displays": hardware["displays"][::-1], "battery": {"capacity": "97%", "cycles": 20}}):
            self.assertEqual(changes(baseline, report), (baseline, []))
        _, events = changes(baseline, {"displays": [screen, screen], "memory": 16 * 2 ** 30,
                                       "drives": [], "battery": {"condition": "Service recommended"}})
        self.assertEqual(len(events), 4)
        for phrase in ("Monitor, Monitor", "8 GB to 16 GB", "500 GB", "Service recommended"):
            self.assertIn(phrase, " ".join(events))

    def test_invalid_unicode_cannot_break_event_storage(self):
        _, events = changes({"os": "Old"}, {"os": "New\ud800"})
        self.assertEqual(events, ["Operating system changed from Old to New"])

    def test_windows_updates_and_linux_kernel(self):
        baseline, _ = changes({}, {"os": "Windows 11", "build": "1"})
        _, events = changes(baseline, {"os": "Windows 11", "build": "2"})
        self.assertEqual(events, ["OS build changed from 1 to 2"])
        baseline, _ = changes({}, {"kernel": "Linux 6.1"})
        _, events = changes(baseline, {"kernel": "Linux 6.2"})
        self.assertEqual(events, ["Kernel changed from Linux 6.1 to Linux 6.2"])
