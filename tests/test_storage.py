import json, math, sqlite3, tempfile, unittest
from pathlib import Path
from unittest import mock

from hub import storage
from hub.storage import BadCode, BadReport, Removed, Store, UnknownToken


def report(cpu=10, **extra):
    base = {"v": 1, "agent_version": "abc",
            "fast": {"cpu": {"busy": cpu}, "gpu": {"busy": 5}, "memory": {"used": 1000},
                     "temps": {"chip_max": 40}}}
    base.update(extra)
    return base


SERIAL = "C02TEST00001"


def both(version):
    return {"mac": version, "windows": version}


def minute(t, cpu, n):
    return {"t": t, "cpu": cpu, "gpu": None, "ram": 1.0, "temp": 30.0, "n": n}


def speed(t, down=94.0, **extra):
    result = dict({"t": t, "down": down, "up": 11.0, "ping": 18.4, "server": "Test City"}, **extra)
    return {"at": t, "result": result, "failed": None}


class StorageTestBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.now = 1_000_000.0
        self.path = str(Path(self.dir.name) / "muster.db")
        self.store = Store(self.path, clock=lambda: self.now)

    def add(self, name="A", token=None, serial=None, platform="mac"):
        code, _ = self.store.new_code()
        return self.store.enrol(code, name, token, serial, platform)

    def add_earlier(self):
        """A device added a day ago, so that it can send readings from before now."""
        self.now -= 86400
        device = self.add()[0]
        self.now += 86400
        return device

    def only(self, version="abc"):
        devices = self.store.devices(both(version))
        self.assertEqual(len(devices), 1)
        return devices[0]

    def points(self, device, range_="week"):
        return {p[0]: p[1:] for p in self.store.history(device, range_)["points"]}

    def rows(self, table):
        return self.store.db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]



class StorageTest(StorageTestBase):
    def test_code_single_use_and_expires(self):
        code, expires = self.store.new_code()
        self.assertEqual(expires, self.now + 600)
        self.store.enrol(code, "A")
        with self.assertRaises(BadCode):
            self.store.enrol(code, "B")
        late, _ = self.store.new_code()
        self.now += 601
        with self.assertRaises(BadCode):
            self.store.enrol(late, "C")

    def test_reenrol_keeps_device_and_history(self):
        device, token = self.add()
        self.store.ingest(device, report(cpu=7))
        self.assertEqual(self.add("Renamed", token), (device, token))
        self.assertEqual(self.only()["name"], "Renamed")
        self.assertEqual(len(self.store.history(device, "hour")["points"]), 1)

    def test_same_name_twice_gives_two_devices(self):
        self.assertNotEqual(self.add("Mac")[0], self.add("Mac")[0])
        self.assertEqual(len(self.store.devices(both("abc"))), 2)

    def test_name_is_cut_and_safe_to_store(self):
        self.add("x" * 100 + "\ud800")
        self.assertEqual(self.only()["name"], "x" * 64)

    def test_secrets_not_stored_in_clear(self):
        code, _ = self.store.new_code()
        pending, _ = self.store.new_code()
        _, token = self.store.enrol(code, "A")
        stored = b"".join(p.read_bytes() for p in Path(self.dir.name).iterdir())
        for secret in (code, pending, token):
            self.assertNotIn(secret.encode(), stored)

    def test_offline_after_30s(self):
        device, _ = self.add()
        self.assertEqual(self.only()["status"], "waiting")
        self.store.ingest(device, report())
        self.now += 30
        self.assertEqual(self.only()["status"], "online")
        self.now += 1
        self.assertEqual(self.only()["status"], "offline")

    def test_wants_missing_sections(self):
        device, _ = self.add()
        self.assertEqual(self.store.ingest(device, report()), ["slow", "hardware"])
        full = report(slow={"disk": {}}, hardware={"hardware": {"chip": "M"}})
        self.assertEqual(self.store.ingest(device, full), [])
        self.assertEqual(self.store.ingest(device, report()), [])
        self.assertEqual(self.only()["sections"]["hardware"]["hardware"]["chip"], "M")

    def test_minute_average(self):
        device, _ = self.add()
        self.store.ingest(device, report(cpu=10))
        self.now += 5
        self.store.ingest(device, report(cpu=30))
        self.assertEqual(self.points(device)[999960][0], 20)
        history = self.store.history(device, "hour")
        self.assertEqual((history["step"], len(history["points"])), (5, 2))

    def test_current_temperature_sensors_are_cleaned_without_changing_history(self):
        device, _ = self.add()
        sent = report()
        self.store.ingest(device, sent)
        history = {range_: self.store.history(device, range_) for range_ in ("hour", "week", "year", "all")}

        long_name = "n" * 80
        markup = "<img src=x onerror=alert(1)>"
        readings = [["s%d" % i, i] for i in range(500, 0, -1)]
        sent["fast"]["temps"]["sensors"] = readings + [[long_name, 1], [markup, 2], ["", 3],
                                                    ["bad", True], ["bad", math.inf], ["bad", "9"], [1, 4]]
        self.store.ingest(device, sent)
        got = self.only()["sections"]["fast"]["temps"]
        expected = [[markup, 2], ["n" * 64, 1]] + [["s%d" % i, i] for i in range(1, 199)]
        self.assertEqual(got, {"chip_max": 40, "sensors": expected})
        for range_, before in history.items():
            self.assertEqual(self.store.history(device, range_), before)

    def test_invalid_temperature_sensors_are_removed(self):
        device, _ = self.add()
        for temps, expected in (({"chip_max": 40, "sensors": "invalid"}, {"chip_max": 40}),
                                ({"chip_max": 40}, {"chip_max": 40}), ("invalid", "invalid")):
            sent = report()
            sent["fast"]["temps"] = temps
            self.store.ingest(device, sent)
            self.assertEqual(self.only()["sections"]["fast"]["temps"], expected)

    def test_pruning(self):
        device, _ = self.add()
        self.store.ingest(device, report())
        self.now += 3601
        self.store.ingest(device, report())
        self.assertEqual((self.rows("samples"), self.rows("minutes")), (1, 2))
        self.now += 604801
        self.store.ingest(device, report())
        self.assertEqual((self.rows("samples"), self.rows("minutes")), (1, 1))

    def test_backfill_larger_n_wins(self):
        device = self.add_earlier()
        for cpu, n in ((1, 2), (50, 12), (99, 1)):
            self.store.ingest(device, report(backfill=[minute(999000, cpu, n)]))
        self.assertEqual(self.points(device)[999000][0], 50)

    def test_live_sample_does_not_replace_fuller_minute(self):
        device = self.add_earlier()
        self.store.ingest(device, report(cpu=10, backfill=[minute(999960, 80, 12)]))
        self.assertEqual(self.points(device)[999960][0], 80)

    def test_backfill_bad_times_dropped(self):
        device, _ = self.add()
        bad = [minute(1_000_140, 1, 12), minute(910_020, 2, 12), {"t": "x"}, 5]
        self.store.ingest(device, report(backfill=bad))
        self.assertEqual(list(self.points(device)), [999960])
        self.assertEqual(self.only()["status"], "online")

    def test_bad_values_become_none(self):
        device, _ = self.add()
        bad = report()
        bad["fast"] = {"cpu": {"busy": math.nan}, "gpu": {"busy": 101},
                       "memory": {"used": 10 ** 400}, "temps": {"chip_max": "x"},
                       "network": [{"down": math.inf}]}
        self.store.ingest(device, bad)
        self.assertEqual(list(self.points(device, "hour").values()), [[None, None, None, None]])
        json.dumps(self.store.devices(both("abc")), allow_nan=False)

    def test_reader_error_section(self):
        device, _ = self.add()
        broken = report()
        broken["fast"]["cpu"] = {"error": "TimeoutExpired"}
        self.store.ingest(device, broken)
        self.assertEqual(self.only()["sections"]["fast"]["cpu"], {"error": "TimeoutExpired"})
        self.assertIsNone(self.points(device, "hour")[1_000_000][0])

    def test_non_object_report_rejected(self):
        device, _ = self.add()
        for bad in ([], {"v": 2}, {"v": 1, "fast": 3}, {"v": 1, "backfill": {}}):
            with self.assertRaises(BadReport):
                self.store.ingest(device, bad)

    def test_same_serial_rejoins_with_new_token(self):
        device, old = self.add("A", serial=SERIAL)
        self.store.ingest(device, report())
        self.store.retire(device)
        self.assertEqual(self.store.devices(both("abc")), [])
        again, new = self.add("Back", serial=SERIAL)
        self.assertEqual(again, device)
        self.assertNotEqual(new, old)
        self.assertEqual((self.only()["name"], self.only()["serial"]), ("Back", SERIAL))
        self.assertEqual(len(self.points(device)), 1)
        with self.assertRaises(UnknownToken):
            self.store.device_for_token(old)

    def test_other_serial_with_copied_token_is_new(self):
        first, token = self.add(serial=SERIAL)
        second, _ = self.add(token=token, serial="C02TEST00002")
        self.assertNotEqual(second, first)
        self.assertEqual(self.store.device_for_token(token), first)

    def test_token_identifies_when_serial_unreadable(self):
        device, token = self.add(serial=SERIAL)
        self.assertEqual(self.add(token=token), (device, token))
        self.store.retire(device)
        again, new = self.add(token=token)
        self.assertEqual(again, device)
        self.assertNotEqual(new, token)
        self.assertEqual(self.only()["serial"], SERIAL)

    def test_serial_attaches_to_known_token(self):
        device, token = self.add()
        self.assertEqual(self.add(token=token, serial=SERIAL)[0], device)
        self.assertEqual(self.only()["serial"], SERIAL)

    def test_odd_serials_are_ignored(self):
        for bad in ("", "0", "C02 TEST 0001", "x" * 33, 12345678901, None):
            self.assertIsNone(storage.clean_serial(bad))
        self.assertNotEqual(self.add(serial="0")[0], self.add(serial="0")[0])

    def test_retire_keeps_data_and_stops_agent(self):
        device, token = self.add()
        self.store.ingest(device, report())
        self.store.retire(device)
        self.assertEqual((self.rows("minutes"), self.rows("sections")), (1, 1))
        with self.assertRaises(Removed):
            self.store.device_for_token(token)
        with self.assertRaises(Removed):
            self.store.ingest(device, report())
        with self.assertRaises(KeyError):
            self.store.history(device, "hour")
        with self.assertRaises(KeyError):
            self.store.retire(device)

    def test_delete_erases_and_stops_agent(self):
        device, token = self.add("Findable-name", serial=SERIAL)
        self.store.ingest(device, report())
        self.store.retire(device)
        self.store.delete(device)
        self.assertEqual((self.rows("devices"), self.rows("minutes"), self.rows("sections")), (0, 0, 0))
        with self.assertRaises(Removed):
            self.store.device_for_token(token)
        stored = b"".join(p.read_bytes() for p in Path(self.dir.name).iterdir())
        for text in (SERIAL, "Findable-name"):
            self.assertNotIn(text.encode(), stored)
        self.assertNotEqual(self.add(token=token, serial=SERIAL)[0], device)
        with self.assertRaises(KeyError):
            self.store.delete(device)

    def test_deleted_mac_added_again_starts_without_old_readings(self):
        device, _ = self.add(serial=SERIAL)
        self.store.delete(device)
        self.now += 120
        again, _ = self.add(serial=SERIAL)
        saved = minute(999960, 70, 12)  # kept on the Mac while it was offline, before the Delete
        self.store.ingest(again, report(backfill=[saved]))
        self.assertNotIn(999960, self.points(again))
        self.assertEqual(self.rows("hours"), 1)

    def test_nas_cannot_be_retired_or_deleted(self):
        self.store.ensure_nas("NAS", "NASSERIAL001")
        self.assertEqual(self.only()["serial"], "NASSERIAL001")
        for action in (self.store.retire, self.store.delete):
            with self.assertRaises(ValueError):
                action("nas")

    def hours(self, device):
        return self.store.db.execute(
            "SELECT t, cpu, cpu_max, n FROM hours WHERE device_id=? ORDER BY t", (device,)).fetchall()

    def test_hour_summary_keeps_average_and_peak(self):
        device, _ = self.add()
        self.store.ingest(device, report(cpu=10))
        self.now += 5
        self.store.ingest(device, report(cpu=90))
        self.assertEqual(self.hours(device), [(997200, 50, 90, 2)])

    def test_late_readings_update_their_hour(self):
        device = self.add_earlier()
        self.store.ingest(device, report(cpu=10))
        late = dict(minute(990000, 20, 12), cpu_max=95)
        self.store.ingest(device, report(cpu=10, backfill=[late]))
        self.assertEqual(self.hours(device)[0], (990000 - 990000 % 3600, 20, 95, 12))

    def test_hours_outlive_minutes_and_retirement(self):
        device, token = self.add(serial=SERIAL)
        self.store.ingest(device, report())
        self.store.retire(device)
        self.now += 400 * 86400
        other, _ = self.add()
        self.store.ingest(other, report())          # triggers pruning
        self.add(serial=SERIAL)
        self.assertEqual(self.points(device), {})
        self.assertEqual(len(self.store.history(device, "all")["points"]), 1)
        self.assertEqual(self.store.history(device, "year")["points"], [])

    def test_long_history_is_bounded_and_keeps_peaks(self):
        device, _ = self.add()
        self.now = 1_700_000_000.0
        rows = [(device, self.now - h * 3600, 10, None, 1, 30, 99 if h == 5000 else 11, None, 1, 31, 60)
                for h in range(3 * 8760)]
        with self.store.db:
            self.store.db.executemany("INSERT INTO hours VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
        got = self.store.history(device, "all")
        self.assertLessEqual(len(got["points"]), 721)
        self.assertEqual(got["step"] % 3600, 0)
        self.assertEqual(max(p[5] for p in got["points"]), 99)

    def test_clear_history_stays_cleared(self):
        device, token = self.add()
        self.store.ingest(device, report(slow={"disk": {}}))
        self.store.clear_history(device)
        self.assertEqual([self.rows(t) for t in ("samples", "minutes", "hours")], [0, 0, 0])
        self.assertIn("fast", self.only()["sections"])
        self.assertEqual(self.store.device_for_token(token), device)
        self.now += 120
        old, new = minute(999900, 1, 12), minute(1_000_020, 2, 12)
        self.store.ingest(device, report(backfill=[old, new]))
        self.assertNotIn(999900, self.points(device))
        self.assertIn(1_000_020, self.points(device))
        with self.assertRaises(KeyError):
            self.store.clear_history("x")

    def test_overview_lists_retired_with_storage(self):
        kept, _ = self.add("Kept", serial=SERIAL)
        gone, _ = self.add("Gone")
        self.store.ingest(kept, report(slow={"disk": {}}))
        self.store.retire(gone)
        rows = {d["id"]: d for d in self.store.overview(both("abc"))}
        self.assertEqual((rows[gone]["status"], rows[gone]["recent_bytes"], rows[gone]["hourly_bytes"]),
                         ("retired", 0, 2 * storage.EVENT_BYTES))
        self.assertEqual((rows[kept]["serial"], rows[kept]["hourly_bytes"]), (SERIAL, 150 + storage.EVENT_BYTES))
        self.assertGreater(rows[kept]["recent_bytes"], 230)
        self.assertNotIn("sections", rows[kept])

    def speed_rows(self):
        return self.store.db.execute("SELECT t, down, up, ping, server FROM speeds ORDER BY t").fetchall()

    def send_speed(self, device, section):
        self.store.ingest(device, report(speed=section))
        return self.only()["sections"]["speed"]

    def test_speed_stored_once(self):
        device = self.add_earlier()
        section = speed(self.now - 60)
        self.assertEqual(self.send_speed(device, section), section)
        self.send_speed(device, section)
        self.assertEqual(self.speed_rows(), [(int(self.now - 60), 94.0, 11.0, 18.4, "Test City")])

    def test_speed_garbage_ignored(self):
        device, _ = self.add()
        good = speed(self.now)["result"]
        bad = ["x", None, [], dict(good, down=True), dict(good, down=-1), dict(good, down=100001),
               dict(good, down=float("nan")), dict(good, up="94"), dict(good, t=self.now + 7200),
               dict(good, t=None), dict(good, t=0)]
        for result in bad:
            stored = self.send_speed(device, {"at": "x", "result": result, "failed": True})
            self.assertEqual(stored, {"at": None, "result": None, "failed": None}, result)
            self.assertIn("fast", self.only()["sections"])
        self.assertEqual(self.speed_rows(), [])
        for ping in (60001, "1", -1):
            self.assertIsNone(self.send_speed(device, speed(self.now, ping=ping))["result"]["ping"])
        self.assertEqual([r[3] for r in self.speed_rows()], [None])

    def test_speed_keeps_only_known_fields(self):
        device, _ = self.add()
        client = {"ip": "203.0.113.9"}
        section = speed(self.now, client=client, server="s" * 500)
        section["client"] = client
        stored = self.send_speed(device, section)
        self.assertEqual(sorted(stored), ["at", "failed", "result"])
        self.assertEqual(sorted(stored["result"]), ["down", "ping", "server", "t", "up"])
        self.assertEqual(len(self.speed_rows()[0][4]), 100)
        self.assertNotIn("203.0.113.9", "\n".join(self.store.db.iterdump()))

    def test_speed_clear_and_delete(self):
        device, _ = self.add()
        old = speed(self.now)
        self.send_speed(device, old)
        self.now += 60
        self.store.clear_history(device)
        self.assertEqual(self.send_speed(device, old)["result"], old["result"])  # the last reading stays
        self.assertEqual(self.speed_rows(), [])
        self.send_speed(device, speed(self.now))
        self.assertEqual(len(self.speed_rows()), 1)
        self.store.delete(device)
        self.assertEqual(self.speed_rows(), [])

    def test_speed_history_ranges(self):
        device = self.add()[0]
        self.now = 400 * 86400.0
        day = 390 * 86400
        for t, down in ((self.now - 8 * 86400, 5), (day, 10), (day + 21600, 30), (self.now - 60, 50)):
            self.store.ingest(device, report(speed=speed(t, down)))
        for range_ in ("hour", "week"):
            got = self.store.speed_history(device, range_)
            self.assertEqual((got["step"], got["from"], got["to"]),
                             (21600, int(self.now) - 7 * 86400, int(self.now)))
            self.assertEqual(got["points"], [[int(self.now - 60), 50, 11.0, 18.4, "Test City"]])
        for range_ in ("year", "all"):
            got = self.store.speed_history(device, range_)
            self.assertEqual(got["step"] % 86400, 0)
            self.assertLessEqual(len(got["points"]), 720)
            self.assertIn(20.0, [p[1] for p in got["points"]], range_)  # one day's two results averaged
        with self.assertRaises(ValueError):
            self.store.speed_history(device, "month")
        self.store.retire(device)
        for missing in (device, "x"):
            with self.assertRaises(KeyError):
                self.store.speed_history(missing, "week")

    def test_speed_in_storage_figures(self):
        device = self.add_earlier()
        self.send_speed(device, speed(self.now))
        before = self.store.overview(both("abc"))[0]["hourly_bytes"]
        self.send_speed(device, speed(self.now - 100))
        self.assertEqual(self.store.overview(both("abc"))[0]["hourly_bytes"] - before, storage.SPEED_BYTES)
        self.assertEqual(storage.SPEED_BYTES, 100)

    def test_size_is_exact_and_shrinks(self):
        device, _ = self.add()
        for i in range(1400):
            self.now += 60
            self.store.ingest(device, report())
        on_disk = sum(p.stat().st_size for p in Path(self.dir.name).iterdir())
        before = self.store.size()
        self.assertEqual(before, on_disk)
        self.store.clear_history(device)
        self.assertLess(self.store.size(), before)

    def test_unknown_token(self):
        with self.assertRaises(UnknownToken):
            self.store.device_for_token("nope")

    def test_outdated_flag(self):
        device, token = self.add()
        self.assertEqual(self.store.device_for_token(token), device)
        self.store.ingest(device, report())
        self.assertFalse(self.only("abc")["outdated"])
        self.assertTrue(self.only("new")["outdated"])
        self.store.ensure_nas("NAS")
        self.store.ingest("nas", {"v": 1, "fast": {}})
        nas = self.store.devices(both("new"))[0]
        self.assertEqual((nas["id"], nas["kind"], nas["outdated"]), ("nas", "nas", False))


class PlatformTest(StorageTestBase):
    def kinds(self):
        return {d["id"]: (d["kind"], d["name"], d["serial"]) for d in self.store.devices(both("abc"))}

    def test_windows_enrols_as_windows(self):
        device = self.add(None, platform="windows")[0]
        self.assertEqual(self.kinds()[device], ("windows", "PC", None))

    def test_kinds_do_not_rejoin_each_other(self):
        mac, token = self.add("Mac", serial=SERIAL)
        pc = self.add("PC", serial=SERIAL, platform="windows")[0]
        other = self.add("PC2", token=token, platform="windows")[0]
        self.assertEqual(len({mac, pc, other}), 3)
        self.assertIsNone(self.kinds()[pc][2])
        self.assertEqual(self.store.device_for_token(token), mac)

    def test_online_serial_guard(self):
        a = self.add("A", serial="ABCD12345678", platform="windows")[0]
        self.store.ingest(a, report())
        b, token = self.add("B", serial="ABCD12345678", platform="windows")
        self.assertNotEqual(a, b)
        self.assertIsNone(self.kinds()[b][2])
        self.assertEqual(self.add("B", token=token, serial="ABCD12345678", platform="windows")[0], b)

    def test_online_pc_rejoins_with_its_own_token(self):
        a, token = self.add("A", serial="ABCD12345678", platform="windows")
        self.store.ingest(a, report())
        self.assertEqual(self.add("A", token=token, serial="ABCD12345678", platform="windows")[0], a)

    def test_offline_serial_rejoins(self):
        a = self.add("A", serial="ABCD12345678", platform="windows")[0]
        self.store.ingest(a, report())
        self.now += 31
        self.assertEqual(self.add("A", serial="ABCD12345678", platform="windows")[0], a)

    def test_outdated_by_kind(self):
        self.store.ensure_nas("NAS")
        mac = self.add("Mac")[0]
        pc = self.add("PC", platform="windows")[0]
        for device in (mac, pc, "nas"):
            self.store.ingest(device, report())
        versions = {"mac": "abc", "windows": "def"}
        for listed in (self.store.devices(versions), self.store.overview(versions)):
            self.assertEqual({d["id"]: d["outdated"] for d in listed}, {"nas": False, mac: False, pc: True})

    def test_online_mac_still_rejoins_by_serial(self):
        a = self.add("A", serial=SERIAL)[0]
        self.store.ingest(a, report())
        self.assertEqual(self.add("A", serial=SERIAL)[0], a)


class TimelineTest(StorageTestBase):
    def hardware(self, device, **info):
        self.store.ingest(device, {"v": 1, "hardware": {"at": self.now, "hardware": info}})

    def events(self, device):
        return [event["text"] for event in self.store.timeline(device)["events"]]

    def test_lifecycle(self):
        device, token = self.add(serial=SERIAL)
        self.hardware(device, battery={"capacity": "94%"})
        self.add(token=token, serial=SERIAL)  # updating the agent does not restore an active device
        self.store.retire(device)
        for missing in (device, "unknown"):
            with self.assertRaises(KeyError):
                self.store.timeline(missing)
        self.assertEqual(self.add(serial=SERIAL)[0], device)
        self.assertEqual(self.events(device), ["Device restored", "Device retired", "Device added"])
        self.assertEqual(len(self.store.timeline(device)["battery"]), 1)
        for _ in range(2):
            self.store.ensure_nas("Server")
        self.assertEqual(self.events("nas"), ["Device added"])

    def test_daily_health_keeps_last_valid_values_per_utc_day(self):
        device, _ = self.add()
        self.hardware(device, battery={"capacity": "95%", "cycles": "90"})
        self.now += 60
        self.hardware(device, battery={"capacity": "94%"})
        first = self.now
        self.now += 60
        self.hardware(device, battery={"capacity": "invalid"})
        self.now += 2 * storage.DAY
        self.hardware(device, battery={"cycles": 94})
        self.assertEqual(self.store.timeline(device)["battery"], [
            {"at": first, "capacity": 94, "cycles": 90},
            {"at": self.now, "capacity": None, "cycles": 94}])
        self.assertEqual(self.events(device), ["Device added"])

    def test_missing_details_and_restarts_preserve_last_good_baseline(self):
        device, _ = self.add(platform="windows")
        self.hardware(device, os="Old")
        self.now += 10
        self.hardware(device, error="Unavailable")
        self.store.db.close()
        self.store = Store(self.path, clock=lambda: self.now)
        self.now += 10
        self.hardware(device, os="New")
        self.now += 10
        self.hardware(device, os="New")
        self.assertEqual(self.events(device), ["Operating system changed from Old to New", "Device added"])

    def test_latest_100_events_are_scoped_to_one_device(self):
        device, _ = self.add()
        other, _ = self.add()
        for n in range(102):
            self.now += 1
            self.hardware(device, os=str(n))
        events = self.store.timeline(device)["events"]
        self.assertEqual(len(events), 100)
        self.assertEqual((events[0]["at"], events[-1]["at"]), (self.now, self.now - 99))
        self.assertEqual(self.events(other), ["Device added"])

    def test_stale_reports_clear_and_delete(self):
        device, _ = self.add()
        old = self.now
        self.now += 10
        self.hardware(device, os="New", battery={"capacity": 93})
        self.now += storage.DAY
        for t in (old, old + 10):
            self.store.ingest(device, {"v": 1, "hardware": {"at": t, "hardware": {
                "os": "Old", "battery": {"capacity": 95}}}})
        self.assertEqual(self.events(device), ["Device added"])
        self.assertEqual(self.only()["sections"]["hardware"]["hardware"]["os"], "New")
        self.assertEqual(len(self.store.timeline(device)["battery"]), 1)
        self.store.clear_history(device)
        self.store.ingest(device, {"v": 1, "hardware": {"at": old + 20, "hardware": {"battery": {"cycles": 2}}}})
        self.assertEqual(self.store.timeline(device), {"events": [], "battery": []})
        self.hardware(device, os="Updated", battery={"cycles": 123})
        self.assertEqual(self.events(device), ["Operating system changed from New to Updated"])
        self.store.delete(device)
        for table in ("baselines", "events", "batteries"):
            self.assertEqual(self.rows(table), 0)


class UpgradeTest(unittest.TestCase):
    ADD_NOTE = ("ALTER TABLE devices ADD COLUMN note TEXT",)

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "muster.db"

    def open(self, upgrades=()):
        with mock.patch.object(storage, "UPGRADES", list(upgrades)):
            store = Store(str(self.path))
        self.addCleanup(store.db.close)
        return store

    def with_device(self):
        store = self.open()
        device = store.enrol(store.new_code()[0], "Kept Mac", None, SERIAL)[0]
        store.db.close()
        return device

    def backups(self):
        return sorted(p.name for p in self.path.parent.iterdir() if ".bak" in p.name)

    def version(self, path=None):
        db = sqlite3.connect(str(path or self.path))
        try:
            return db.execute("PRAGMA user_version").fetchone()[0]
        finally:
            db.close()

    def columns(self, path=None):
        db = sqlite3.connect(str(path or self.path))
        try:
            return [row[1] for row in db.execute("PRAGMA table_info(devices)")]
        finally:
            db.close()

    def test_adds_the_speed_table(self):
        before = storage.SCHEMA.split(storage.SPEED_TABLE)[0]
        self.assertNotIn("speeds", before)
        with mock.patch.object(storage, "SCHEMA", before):
            old = self.open()
        with old.db:
            old.db.execute("INSERT INTO devices(id, name, kind, added_at) VALUES('mac', 'Kept Mac', 'mac', 1)")
        old.db.close()
        store = Store(str(self.path))
        self.addCleanup(store.db.close)
        self.assertEqual([d["name"] for d in store.devices({})], ["Kept Mac"])
        self.assertEqual(self.version(), 3)
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM speeds").fetchone()[0], 0)
        self.assertEqual(self.backups(), ["muster.db.v1.bak"])
        copy = sqlite3.connect(str(self.path.parent / "muster.db.v1.bak"))
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT name FROM sqlite_master WHERE name='speeds'").fetchall(), [])

    def test_timeline_upgrade_uses_stored_hardware_without_fabricating_old_readings(self):
        before = storage.SCHEMA.split(storage.TIMELINE_TABLES[0])[0]
        with mock.patch.object(storage, "SCHEMA", before):
            old = self.open(storage.UPGRADES[:1])
        with old.db:
            old.db.executemany("INSERT INTO devices(id, name, kind, added_at, cleared_at) VALUES(?, 'A', 'mac', 1, ?)",
                               [("kept", 1.000001), ("cleared", 20)])
            details = {"hardware": {"os": "Old", "battery": {"capacity": 97}}}
            old.db.execute("INSERT INTO sections VALUES('kept', 'hardware', ?)", (json.dumps(details),))
        old.db.close()
        store = self.open(storage.UPGRADES)
        self.assertEqual(self.version(), 3)
        self.assertEqual(self.backups(), ["muster.db.v2.bak"])
        self.assertEqual(store.timeline("cleared"), {"events": [], "battery": []})
        self.assertEqual(store.timeline("kept"), {"events": [{"at": 1, "text": "Device added"}], "battery": []})
        store.ingest("kept", report(hardware={"hardware": {"os": "New"}}))
        self.assertEqual(store.timeline("kept")["events"][0]["text"], "Operating system changed from Old to New")

    def test_new_database_is_numbered_and_not_copied(self):
        self.open([self.ADD_NOTE]).db.close()
        self.assertEqual(self.version(), 2)
        self.assertEqual(self.backups(), [])

    def test_unnumbered_database_is_the_first_layout(self):
        self.with_device()
        db = sqlite3.connect(str(self.path))
        db.execute("PRAGMA user_version=0")
        db.close()
        self.assertEqual([d["name"] for d in self.open().devices(both("v"))], ["Kept Mac"])
        self.assertEqual(self.version(), 1)
        self.assertEqual(self.backups(), [])

    def test_upgrade_keeps_data_and_copies_the_old_database_first(self):
        self.with_device()
        store = self.open([self.ADD_NOTE])
        self.assertEqual([d["name"] for d in store.devices(both("v"))], ["Kept Mac"])
        self.assertEqual(self.version(), 2)
        self.assertIn("note", self.columns())
        self.assertEqual(self.backups(), ["muster.db.v1.bak"])
        copy = self.path.parent / "muster.db.v1.bak"
        self.assertEqual(self.version(copy), 1)
        self.assertNotIn("note", self.columns(copy))
        self.assertIn(b"Kept Mac", copy.read_bytes())

    def test_failed_upgrade_changes_nothing(self):
        self.with_device()
        with self.assertRaises(sqlite3.OperationalError):
            self.open([self.ADD_NOTE + ("ALTER TABLE missing ADD COLUMN x",)])
        self.assertEqual(self.version(), 1)
        self.assertNotIn("note", self.columns())
        self.assertEqual([d["name"] for d in self.open().devices(both("v"))], ["Kept Mac"])

    def test_older_muster_refuses_a_newer_database(self):
        self.with_device()
        self.open([self.ADD_NOTE]).db.close()
        before = self.path.read_bytes()
        with self.assertRaises(storage.NewerDatabase) as caught:
            self.open()
        self.assertIn("newer version of Muster", str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_delete_and_clear_remove_the_old_copies(self):
        device = self.with_device()
        for action in ("clear_history", "delete"):
            copy = self.path.parent / "muster.db.v1.bak"
            copy.write_bytes(b"Kept Mac")
            store = self.open()
            getattr(store, action)(device)
            self.assertEqual(self.backups(), [], action)
            store.db.close()


if __name__ == "__main__":
    unittest.main()
