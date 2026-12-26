import unittest

from agent.metrics import metrics
from agent.sensors import clean
from tests.demo import fast


class DemoTemperatureTest(unittest.TestCase):
    def test_mac_has_shuffled_repeated_sensors(self):
        temps = fast(1000, 12)["temps"]
        readings = temps["sensors"]
        names = [name for name, _ in readings]
        self.assertEqual(len(readings), 55)
        self.assertLess(len(set(names)), len(names))
        self.assertNotEqual(readings, clean(readings))
        self.assertIn("<img src=x onerror=alert(1)>", names)
        chip = [value for name, value in readings if "tdie" in name]
        self.assertEqual(max(chip), temps["chip_max"])
        self.assertAlmostEqual(sum(chip) / len(chip), temps["chip_avg"])

    def test_server_has_core_and_other_readings_and_a_history_sample(self):
        reading = fast(1000, 5, nas=True)
        temps = reading["temps"]
        self.assertEqual(len(temps["sensors"]), 3)
        names = {name for name, _ in temps["sensors"]}
        self.assertEqual({name for name in names if name.startswith("Core ")}, {"Core 0", "Core 1"})
        self.assertIsNotNone(metrics(reading)["temp"])

    def test_legacy_mac_temperature_has_no_sensor_list(self):
        temps = fast(1000, 3, sensors=False)["temps"]
        self.assertIsNotNone(temps["chip_max"])
        self.assertNotIn("sensors", temps)
