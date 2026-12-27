"""SQLite storage: devices, enrolment codes, latest readings and history."""
import glob, hashlib, json, math, os, re, secrets, sqlite3, threading, time

from agent import sensors
from agent.metrics import METRICS, metrics, valid
from hub import timeline
from hub.bundle import PLATFORMS

CODE_TTL = 600
OFFLINE_AFTER = 30
HOUR, DAY, WEEK = 3600, 86400, 7 * 86400
SECTIONS = ("fast", "slow", "hardware", "speed")
SPEED_STEP = 6 * HOUR  # how often devices test their internet speed
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no look-alikes, no leading dash
COLUMNS = ", ".join(METRICS)
PEAKS = tuple(m + "_max" for m in METRICS)
# Rough bytes per stored row, including its index, for the storage estimates on the settings page.
SAMPLE_BYTES, MINUTE_BYTES, HOUR_BYTES, SPEED_BYTES = 80, 150, 150, 100
EVENT_BYTES, BATTERY_BYTES = 120, 80
HISTORY_TABLES = ("samples", "minutes", "hours", "speeds", "events", "batteries", "baselines")
POINTS = 720  # long charts are grouped into at most this many steps (plus a partial one)
# Changing the database layout: change SCHEMA below to the new layout, and add to the end of
# UPGRADES the statements that bring an existing database from the previous layout to it. Never
# edit or remove an earlier entry. A database's number (PRAGMA user_version) is 1 plus the
# upgrades it has had; 0 means it was made before numbering, with the first layout.
SPEED_TABLE = """CREATE TABLE IF NOT EXISTS speeds(device_id TEXT, t INTEGER, down REAL, up REAL, ping REAL,
  server TEXT, PRIMARY KEY(device_id, t))"""
TIMELINE_TABLES = (
    "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, device_id TEXT, t REAL, text TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS event_time ON events(device_id, t, id)",
    "CREATE TABLE IF NOT EXISTS baselines(device_id TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS batteries(device_id TEXT, day INTEGER, t REAL, capacity REAL, cycles INTEGER, "
    "PRIMARY KEY(device_id, day))",
)
# Enrolment used to read the clock twice for added_at and cleared_at. Allow a millisecond
# between them, but leave the event out if the device's history was cleared later.
ADMIN_TABLE = ("CREATE TABLE IF NOT EXISTS administrator("
               "id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL, password_hash TEXT NOT NULL)")
UPGRADES = [(SPEED_TABLE,), TIMELINE_TABLES + (
    "INSERT INTO events(device_id, t, text) SELECT id, added_at, 'Device added' FROM devices "
    "WHERE cleared_at <= added_at + 0.001",
), (ADMIN_TABLE,)]
SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
  token_hash TEXT UNIQUE, serial TEXT UNIQUE, added_at REAL NOT NULL, last_seen REAL, agent_version TEXT,
  retired INTEGER NOT NULL DEFAULT 0, cleared_at REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS revoked(token_hash TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS codes(hash TEXT PRIMARY KEY, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sections(device_id TEXT, name TEXT, body TEXT NOT NULL,
  PRIMARY KEY(device_id, name));
CREATE TABLE IF NOT EXISTS samples(device_id TEXT, t INTEGER, cpu REAL, gpu REAL, ram REAL,
  temp REAL, PRIMARY KEY(device_id, t));
CREATE TABLE IF NOT EXISTS minutes(device_id TEXT, t INTEGER, cpu REAL, gpu REAL, ram REAL,
  temp REAL, cpu_max REAL, gpu_max REAL, ram_max REAL, temp_max REAL, n INTEGER NOT NULL,
  PRIMARY KEY(device_id, t));
CREATE TABLE IF NOT EXISTS hours(device_id TEXT, t INTEGER, cpu REAL, gpu REAL, ram REAL,
  temp REAL, cpu_max REAL, gpu_max REAL, ram_max REAL, temp_max REAL, n INTEGER NOT NULL,
  PRIMARY KEY(device_id, t));
""" + SPEED_TABLE + ";\n" + ";\n".join(TIMELINE_TABLES) + ";\n" + ADMIN_TABLE + ";\n"


class BadCode(Exception):
    pass


class UnknownToken(Exception):
    pass


class Removed(Exception):
    pass


class BadReport(ValueError):
    pass


class NewerDatabase(Exception):
    pass


def _prepare(db, path):
    """Bring the database to this version's layout, keeping a copy of the old one first."""
    latest = 1 + len(UPGRADES)
    number = db.execute("PRAGMA user_version").fetchone()[0]
    if number > latest:
        raise NewerDatabase("%s was last used by a newer version of Muster. Run that version, or "
                            "restore the copy it made before upgrading (see README)." % path)
    existing = db.execute("SELECT 1 FROM sqlite_master WHERE name='devices'").fetchone()
    db.execute("PRAGMA journal_mode=WAL")
    if existing:
        number = number or 1
        if number < latest:
            _copy(db, "%s.v%d.bak" % (path, number))
        for step in range(number, latest):
            with db:  # all of one upgrade, or none of it
                db.execute("BEGIN IMMEDIATE")
                for statement in UPGRADES[step - 1]:
                    db.execute(statement)
                db.execute("PRAGMA user_version=%d" % (step + 1))
    # In one transaction, so a new database never exists without its number.
    db.executescript("BEGIN;%sPRAGMA user_version=%d;COMMIT;" % (SCHEMA, latest))


def _copy(db, target):
    part = target + ".part"
    leftovers = (part, part + "-wal", part + "-shm")
    _remove(leftovers)
    copy = sqlite3.connect(part)
    try:
        db.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
    finally:
        copy.close()
    os.replace(part, target)
    _remove(leftovers)


def _remove(paths):
    for path in paths:
        if os.path.exists(path):
            os.remove(path)


def _hash(secret):
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


SERIAL = re.compile(r"[A-Za-z0-9]{8,32}")


def clean_serial(value):
    """A serial number as Apple and Synology write them, or None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if SERIAL.fullmatch(value) else None


def _text(value, limit, default):
    if not isinstance(value, str):
        return default
    value = value.encode("utf-8", "ignore").decode().strip()
    return value[:limit] or default


def _weighted(columns):
    """SQL for the average of each column weighted by n, then the highest of each peak."""
    averages = ["SUM(%s*n) / SUM(CASE WHEN %s IS NOT NULL THEN n END)" % (m, m) for m in METRICS]
    return ", ".join(averages + ["MAX(%s)" % p for p in columns])


def _clean(value, depth=0):
    """Drop numbers a browser or the database cannot hold."""
    if depth > 20:
        return None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value if -2 ** 63 <= value < 2 ** 63 else None
    if isinstance(value, dict):
        return {k: _clean(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v, depth + 1) for v in value]
    return value


def _within(value, high):
    """The value if it is a number from 0 to `high`, else None."""
    return value if type(value) in (int, float) and 0 <= value <= high else None


def _speed(section, now):
    """A speed section with only the known fields, so that nothing else about a connection is kept."""
    result = section.get("result")
    if isinstance(result, dict):
        t = _within(result.get("t"), now + HOUR)
        down, up = _within(result.get("down"), 100000), _within(result.get("up"), 100000)
        if t and down is not None and up is not None:
            result = {"t": t, "down": down, "up": up, "ping": _within(result.get("ping"), 60000),
                      "server": _text(result.get("server"), 100, None)}
        else:
            result = None
    else:
        result = None
    return {"at": _within(section.get("at"), now + HOUR), "result": result,
            "failed": _within(section.get("failed"), now + HOUR)}


class Store:
    def __init__(self, path, clock=time.time):
        self.clock, self.path = clock, path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA secure_delete=ON")  # erased names and serials do not linger in the file
        self.db.execute("PRAGMA temp_store=MEMORY")
        try:
            _prepare(self.db, path)
        except BaseException:
            self.db.close()
            raise
        self.pruned, self.touched = 0, set()

    def new_code(self):
        code = "".join(secrets.choice(ALPHABET) for _ in range(12))
        expires = self.clock() + CODE_TTL
        with self.lock, self.db:
            self.db.execute("INSERT INTO codes VALUES(?, ?)", (_hash(code), expires))
        return code, expires

    def enrol(self, code, name, token=None, serial=None, platform="mac"):
        """Recognise a returning device of the same platform by serial number, else by its token,
        else add it."""
        name, serial = _text(name, 64, PLATFORMS[platform]), clean_serial(serial)
        with self.lock:
            with self.db:  # committed on its own, so a code can never be used twice
                row = self.db.execute("SELECT expires_at FROM codes WHERE hash=?", (_hash(code),)).fetchone()
                self.db.execute("DELETE FROM codes WHERE hash=?", (_hash(code),))
            if row is None or row[0] < self.clock():
                raise BadCode()
            with self.db:
                own = None  # the entry this token belongs to, if it is of this platform
                if isinstance(token, str):
                    own = self.db.execute("SELECT id, serial, retired FROM devices WHERE token_hash=? AND kind=?",
                                          (_hash(token), platform)).fetchone()
                if serial:
                    holder = self.db.execute("SELECT id, kind, last_seen, token_hash FROM devices WHERE serial=?",
                                             (serial,)).fetchone()
                    if holder and holder[1] != platform:
                        serial = None  # serial numbers are unique across the whole list
                    elif holder and platform == "windows" and self._status(holder[2], self.clock()) == "online"                             and not (own and own[0] == holder[0]):
                        serial = None  # two PCs with one placeholder serial: do not take over a running one
                    elif holder:
                        return self._rejoin(holder[0], name)
                # A different serial means a copied token (Migration Assistant): a new device.
                if own and not (serial and own[1]):
                    device = own[0]
                    if serial:
                        self.db.execute("UPDATE devices SET serial=? WHERE id=?", (serial, device))
                    if serial or own[2]:
                        return self._rejoin(device, name)
                    self.db.execute("UPDATE devices SET name=? WHERE id=?", (name, device))
                    return device, token
                device, new = secrets.token_hex(6), secrets.token_urlsafe(32)
                # Readings from before this entry existed (kept on a device that was deleted) are dropped.
                now = self.clock()
                self.db.execute("INSERT INTO devices(id, name, kind, token_hash, serial, added_at, cleared_at) "
                                "VALUES(?,?,?,?,?,?,?)",
                                (device, name, platform, _hash(new), serial, now, now))
                self._event(device, now, "Device added")
        return device, new

    def _rejoin(self, device, name):
        """A new token for a known Mac; the old one stops working."""
        token = secrets.token_urlsafe(32)
        if self.db.execute("SELECT retired FROM devices WHERE id=?", (device,)).fetchone()[0]:
            self._event(device, self.clock(), "Device restored")
        self.db.execute("UPDATE devices SET name=?, token_hash=?, retired=0 WHERE id=?",
                        (name, _hash(token), device))
        return device, token

    def ensure_nas(self, name, serial=None):
        serial = clean_serial(serial)
        with self.lock, self.db:
            now = self.clock()
            if self.db.execute("INSERT OR IGNORE INTO devices(id, name, kind, added_at) VALUES('nas', ?, 'nas', ?)",
                               (name, now)).rowcount:
                self._event("nas", now, "Device added")
            self.db.execute("UPDATE devices SET name=? WHERE id='nas'", (name,))
            if serial:
                self.db.execute("UPDATE devices SET serial=? WHERE id='nas' AND NOT EXISTS("
                                "SELECT 1 FROM devices WHERE serial=? AND id!='nas')", (serial, serial))
        return "nas"

    def device_for_token(self, token):
        with self.lock:
            row = self.db.execute("SELECT id, retired FROM devices WHERE token_hash=?",
                                  (_hash(token),)).fetchone()
            revoked = row is None and self.db.execute("SELECT 1 FROM revoked WHERE token_hash=?",
                                                      (_hash(token),)).fetchone()
        if revoked:
            raise Removed()
        if row is None:
            raise UnknownToken()
        if row[1]:
            raise Removed()
        return row[0]

    def ingest(self, device, report):
        if not isinstance(report, dict) or report.get("v") != 1:
            raise BadReport("not a version 1 report")
        if any(name in report and not isinstance(report[name], dict) for name in SECTIONS):
            raise BadReport("section is not an object")
        backfill = report.get("backfill", [])
        if not isinstance(backfill, list):
            raise BadReport("backfill is not a list")
        now = self.clock()
        with self.lock, self.db:
            row = self.db.execute("SELECT retired, cleared_at FROM devices WHERE id=?", (device,)).fetchone()
            if row is None or row[0]:
                raise Removed()
            cleared = row[1]
            self.db.execute("UPDATE devices SET last_seen=?, agent_version=? WHERE id=?",
                            (now, _text(report.get("agent_version"), 32, None), device))
            for name in SECTIONS:
                if name in report:
                    section = report[name]
                    if name == "fast":
                        temps = section.get("temps")
                        if isinstance(temps, dict) and "sensors" in temps:
                            temps = temps.copy()
                            readings = temps.pop("sensors")
                            if isinstance(readings, list):
                                temps["sensors"] = sensors.clean(readings)
                            section = dict(section, temps=temps)
                    part = _speed(section, now) if name == "speed" else _clean(section)
                    if name == "hardware" and not self._hardware(device, part, now, cleared):
                        continue
                    body = json.dumps(part, allow_nan=False)
                    self.db.execute("INSERT OR REPLACE INTO sections VALUES(?,?,?)", (device, name, body))
            self.touched = set()
            if "speed" in report:
                self._speed_row(device, _speed(report["speed"], now)["result"], cleared)
            for item in backfill[:1440]:
                self._backfill(device, item, now, cleared)
            if "fast" in report:
                self._sample(device, int(now), metrics(report["fast"]))
            for hour in self.touched:
                self._hour(device, hour)
            if now - self.pruned >= 60:
                self._prune(now)
            stored = {r[0] for r in self.db.execute("SELECT name FROM sections WHERE device_id=?", (device,))}
        return [name for name in ("slow", "hardware") if name not in stored]

    def _event(self, device, now, text):
        self.db.execute("INSERT INTO events(device_id, t, text) VALUES(?,?,?)", (device, now, text))

    def _hardware(self, device, section, now, cleared):
        """Record changes at hub time. Reject stale reports before replacing the latest details."""
        at = _within(section.get("at"), now + HOUR)
        row = self.db.execute("SELECT body FROM sections WHERE device_id=? AND name='hardware'",
                              (device,)).fetchone()
        last = json.loads(row[0]) if row else {}
        last_at = _within(last.get("at"), now + HOUR)
        if at is not None and (at < cleared or (last_at is not None and at <= last_at)):
            return False
        row = self.db.execute("SELECT body FROM baselines WHERE device_id=?", (device,)).fetchone()
        previous = json.loads(row[0]) if row else {}
        if not row and isinstance(last.get("hardware"), dict):
            # First observation after an upgrade or Clear history. Compare with the last known details.
            previous, _ = timeline.changes({}, last["hardware"])
        hardware = section.get("hardware")
        if not isinstance(hardware, dict) or "error" in hardware:
            hardware = {}
        baseline, events = timeline.changes(previous, hardware)
        if not row or baseline != previous:
            self.db.execute("INSERT OR REPLACE INTO baselines VALUES(?,?)", (device, json.dumps(baseline)))
        for text in events:
            self._event(device, now, text)
        reading = timeline.battery(hardware)
        if reading is not None:
            self.db.execute("INSERT INTO batteries VALUES(?,?,?,?,?) ON CONFLICT(device_id, day) DO UPDATE SET "
                            "t=excluded.t, capacity=COALESCE(excluded.capacity, capacity), "
                            "cycles=COALESCE(excluded.cycles, cycles)", (device, int(now // DAY), now, *reading))
        return True

    def _speed_row(self, device, result, cleared):
        if result and result["t"] >= cleared:  # not one measured before Clear history was pressed
            self.db.execute("INSERT OR IGNORE INTO speeds VALUES(?,?,?,?,?,?)",
                            (device, int(result["t"]), result["down"], result["up"], result["ping"],
                             result["server"]))

    def _sample(self, device, t, values):
        self.db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?)",
                        (device, t, *(values[m] for m in METRICS)))
        start = t - t % 60
        figures = ", ".join(["AVG(%s)" % m for m in METRICS] + ["MAX(%s)" % m for m in METRICS])
        row = self.db.execute("SELECT %s, COUNT(*) FROM samples WHERE device_id=? AND t>=? AND t<?" % figures,
                              (device, start, start + 60)).fetchone()
        self._minute(device, start, row[:-1], row[-1])

    def _backfill(self, device, item, now, cleared):
        if not isinstance(item, dict):
            return
        t, n = item.get("t"), item.get("n")
        if not all(type(x) in (int, float) and 0 < x < 2 ** 40 for x in (t, n)):
            return
        t = int(t) - int(t) % 60
        if not now - DAY - 60 <= t <= now + 60:  # the Mac's clock is wrong, or it is too old
            return
        if t < cleared:  # saved before Clear history was pressed
            return
        averages = [valid(m, item.get(m)) for m in METRICS]
        peaks = [valid(m, item.get(m + "_max")) for m in METRICS]
        peaks = [a if p is None else p for a, p in zip(averages, peaks)]  # an older agent sends none
        self._minute(device, t, averages + peaks, min(int(n), 60))

    def _minute(self, device, t, values, n):
        """Keep whichever version of a minute was made from more samples."""
        old = self.db.execute("SELECT n FROM minutes WHERE device_id=? AND t=?", (device, t)).fetchone()
        if old is None or n >= old[0]:
            self.db.execute("INSERT OR REPLACE INTO minutes VALUES(?,?,?,?,?,?,?,?,?,?,?)", (device, t, *values, n))
            self.touched.add(t - t % HOUR)

    def _hour(self, device, start):
        """Summarise one hour from its minutes. Late readings recompute it."""
        row = self.db.execute("SELECT %s, SUM(n) FROM minutes WHERE device_id=? AND t>=? AND t<?"
                              % _weighted(PEAKS), (device, start, start + HOUR)).fetchone()
        if row[-1]:
            self.db.execute("INSERT OR REPLACE INTO hours VALUES(?,?,?,?,?,?,?,?,?,?,?)", (device, start, *row))

    def _prune(self, now):
        self.db.execute("DELETE FROM samples WHERE t<?", (now - HOUR,))
        self.db.execute("DELETE FROM minutes WHERE t<?", (now - WEEK,))
        self.db.execute("DELETE FROM codes WHERE expires_at<?", (now,))
        self.pruned = now

    def devices(self, versions):
        now = self.clock()
        out = []
        with self.lock:
            rows = self.db.execute("SELECT id, name, kind, last_seen, agent_version, serial FROM devices "
                                   "WHERE retired=0 ORDER BY kind!='nas', added_at, rowid").fetchall()
            for device, name, kind, seen, version, serial in rows:
                status = self._status(seen, now)
                sections = {n: json.loads(b) for n, b in self.db.execute(
                    "SELECT name, body FROM sections WHERE device_id=?", (device,))}
                out.append({"id": device, "name": name, "kind": kind, "status": status, "last_seen": seen,
                            "agent_version": version, "serial": serial, "sections": sections,
                            "outdated": self._outdated(kind, version, versions)})
        return out

    @staticmethod
    def _outdated(kind, version, versions):
        """Whether an agent differs from the one this hub hands out for its platform."""
        return kind in PLATFORMS and version is not None and version != versions.get(kind)

    @staticmethod
    def _status(seen, now):
        return "waiting" if seen is None else ("online" if now - seen <= OFFLINE_AFTER else "offline")

    def overview(self, versions):
        """Every device, retired ones too, with an estimate of the space its data takes."""
        now, out = self.clock(), []
        with self.lock:
            rows = self.db.execute("SELECT id, name, kind, serial, added_at, last_seen, agent_version, retired "
                                   "FROM devices ORDER BY kind!='nas', retired, added_at, rowid").fetchall()
            for device, name, kind, serial, added, seen, version, retired in rows:
                count = lambda table: self.db.execute("SELECT COUNT(*) FROM %s WHERE device_id=?" % table,
                                                      (device,)).fetchone()[0]
                text = self.db.execute("SELECT COALESCE(SUM(LENGTH(body)), 0) FROM sections WHERE device_id=?",
                                       (device,)).fetchone()[0]
                fast = self.db.execute("SELECT body FROM sections WHERE device_id=? AND name='fast'",
                                       (device,)).fetchone()
                update = json.loads(fast[0]).get("agent_update") if fast else None
                out.append({"id": device, "name": name, "kind": kind, "serial": serial, "added_at": added,
                            "agent_update": update if isinstance(update, str) else None,
                            "last_seen": seen, "agent_version": version,
                            "status": "retired" if retired else self._status(seen, now),
                            "outdated": self._outdated(kind, version, versions),
                            "recent_bytes": text + SAMPLE_BYTES * count("samples") + MINUTE_BYTES * count("minutes"),
                            "hourly_bytes": HOUR_BYTES * count("hours") + SPEED_BYTES * count("speeds")
                            + EVENT_BYTES * count("events") + BATTERY_BYTES * count("batteries")})
        return out

    def size(self):
        """Bytes the database takes on disk, exactly."""
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total

    def history(self, device, range_):
        if range_ in ("year", "all"):
            return self._long_history(device, range_)
        if range_ not in ("hour", "week"):
            raise ValueError("unknown range")
        table, step, length = ("samples", 5, HOUR) if range_ == "hour" else ("minutes", 60, WEEK)
        now = int(self.clock())
        with self.lock:
            if not self.db.execute("SELECT 1 FROM devices WHERE id=? AND retired=0", (device,)).fetchone():
                raise KeyError(device)
            rows = self.db.execute("SELECT t, %s FROM %s WHERE device_id=? AND t>=? ORDER BY t" % (COLUMNS, table),
                                   (device, now - length - step)).fetchall()
        return {"step": step, "from": now - length, "to": now, "points": [list(r) for r in rows]}

    def _long_history(self, device, range_):
        """Hourly summaries grouped into steps of whole hours: [t, 4 averages, 4 peaks]."""
        now = int(self.clock())
        with self.lock:
            if not self.db.execute("SELECT 1 FROM devices WHERE id=? AND retired=0", (device,)).fetchone():
                raise KeyError(device)
            if range_ == "year":
                start = now - 365 * DAY
            else:
                first = self.db.execute("SELECT MIN(t) FROM hours WHERE device_id=?", (device,)).fetchone()[0]
                start = int(first) if first is not None else now - DAY
            start -= start % HOUR
            step = max(1, math.ceil((now - start) / POINTS / HOUR)) * HOUR
            rows = self.db.execute(
                "SELECT ? + CAST((t - ?) / ? AS INTEGER) * ? AS b, %s FROM hours "
                "WHERE device_id=? AND t>=? GROUP BY b ORDER BY b" % _weighted(PEAKS),
                (start, start, step, step, device, start)).fetchall()
        return {"step": step, "from": start, "to": now, "points": [list(r) for r in rows]}

    def speed_history(self, device, range_):
        """Speed test results as [t, down, up, ping, server]. Long ranges average whole days."""
        if range_ not in ("hour", "week", "year", "all"):
            raise ValueError("unknown range")
        now = int(self.clock())
        with self.lock:
            if not self.db.execute("SELECT 1 FROM devices WHERE id=? AND retired=0", (device,)).fetchone():
                raise KeyError(device)
            if range_ in ("hour", "week"):  # an hour holds at most one result, so it shows a week
                start, step = now - WEEK, SPEED_STEP
                rows = self.db.execute("SELECT t, down, up, ping, server FROM speeds "
                                       "WHERE device_id=? AND t>=? ORDER BY t", (device, start)).fetchall()
            else:
                first = self.db.execute("SELECT MIN(t) FROM speeds WHERE device_id=?", (device,)).fetchone()[0]
                start = now - 365 * DAY if range_ == "year" else now - DAY if first is None else first
                start -= start % DAY
                step = max(1, math.ceil((now - start + 1) / (POINTS - 1) / DAY)) * DAY
                rows = self.db.execute(
                    "SELECT ? + CAST((t - ?) / ? AS INTEGER) * ? AS b, AVG(down), AVG(up), AVG(ping), NULL "
                    "FROM speeds WHERE device_id=? AND t>=? GROUP BY b ORDER BY b",
                    (start, start, step, step, device, start)).fetchall()
        return {"step": step, "from": start, "to": now, "points": [list(r) for r in rows]}

    def timeline(self, device):
        """The latest 100 events and one battery reading per observed UTC day."""
        with self.lock:
            if not self.db.execute("SELECT 1 FROM devices WHERE id=? AND retired=0", (device,)).fetchone():
                raise KeyError(device)
            events = [{"at": t, "text": text} for t, text in self.db.execute(
                "SELECT t, text FROM events WHERE device_id=? ORDER BY t DESC, id DESC LIMIT 100", (device,))]
            battery = [{"at": t, "capacity": capacity, "cycles": cycles} for t, capacity, cycles in self.db.execute(
                "SELECT t, capacity, cycles FROM batteries WHERE device_id=? ORDER BY day", (device,))]
        return {"events": events, "battery": battery}

    def clear_history(self, device):
        """Erase one device's history. The device, its details and its last reading stay."""
        with self.lock:
            with self.db:
                if not self.db.execute("UPDATE devices SET cleared_at=? WHERE id=?",
                                       (self.clock(), device)).rowcount:
                    raise KeyError(device)
                for table in HISTORY_TABLES:
                    self.db.execute("DELETE FROM %s WHERE device_id=?" % table, (device,))
            self._shrink()

    def retire(self, device):
        """Stop a Mac and keep everything about it, so that it can rejoin."""
        if device == "nas":
            raise ValueError("the NAS cannot be retired")
        with self.lock, self.db:
            if not self.db.execute("UPDATE devices SET retired=1 WHERE id=? AND retired=0", (device,)).rowcount:
                raise KeyError(device)
            self._event(device, self.clock(), "Device retired")

    def delete(self, device):
        """Erase a Mac completely. Its agent is told to stop if it ever reports again."""
        if device == "nas":
            raise ValueError("the NAS cannot be deleted")
        with self.lock:
            with self.db:
                row = self.db.execute("SELECT token_hash FROM devices WHERE id=?", (device,)).fetchone()
                if row is None:
                    raise KeyError(device)
                if row[0]:
                    self.db.execute("INSERT OR IGNORE INTO revoked VALUES(?)", (row[0],))
                for table in ("sections", *HISTORY_TABLES, "devices"):
                    self.db.execute("DELETE FROM %s WHERE %s=?" % (table, "id" if table == "devices" else "device_id"),
                                    (device,))
            self._shrink()

    def _shrink(self):
        """Give freed space back to the disk, leaving no erased rows in the files."""
        for copy in glob.glob(glob.escape(self.path) + ".v*.bak*"):
            os.remove(copy)  # copies made before upgrades still hold what was just erased
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.execute("VACUUM")
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
