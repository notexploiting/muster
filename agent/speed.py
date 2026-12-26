"""Internet speed tests: when they run, and how a Mac measures one. The hub uses the same
schedule for the server."""
import json, math, os, subprocess, time
from pathlib import Path

NETWORK_QUALITY = "/usr/bin/networkQuality"
INTERVAL, RETRY, START_DELAY, TIMEOUT = 6 * 3600, 3600, 180, 120
POLL = 30
WAKE_GAP = 120  # a longer pause between two steps means the computer slept
HOTSPOT_GATEWAY = "172.20.10.1"  # an iPhone's Personal Hotspot
VPN_INTERFACES = ("utun", "ipsec", "ppp", "tun", "tap", "gif")  # they run over the real connection
FIELDS = ("down", "up", "ping", "server")


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


class SpeedTester:
    """Runs `measure()` when a test is due and remembers the outcome across restarts."""

    def __init__(self, state_path, measure, interval=INTERVAL, clock=time.time, blocked=lambda: False):
        self.path, self.measure, self.interval = Path(state_path), measure, interval
        self.clock, self.blocked = clock, blocked
        self.attempt, self.result, self.failed = self._load()
        self.published = self._section()
        self.stepped, self.not_before = None, 0

    def _load(self):
        try:
            state = json.loads(self.path.read_text())
            attempt, result, failed = state.get("attempt"), state.get("result"), state.get("failed")
        except (OSError, ValueError, AttributeError):
            return None, None, None
        return (attempt if _number(attempt) else None, result if isinstance(result, dict) else None,
                failed if _number(failed) else None)

    def _save(self):
        temp = self.path.with_name(self.path.name + ".new")
        try:
            temp.write_text(json.dumps({"attempt": self.attempt, "result": self.result, "failed": self.failed}))
            os.replace(temp, self.path)
        except OSError as e:
            print("could not save the speed test:", e, flush=True)

    def _section(self):
        if self.attempt is None or (self.result is None and self.failed is None):
            return None
        return {"at": self.attempt, "result": self.result, "failed": self.failed}

    def section(self):
        """The report section, or None before the first finished test."""
        return self.published

    def _due(self, now):
        if self.attempt is None or self.attempt > now:  # never tested, or the clock went back
            return True
        return now - self.attempt >= (RETRY if self.failed == self.attempt else self.interval)

    def step(self):
        """Call about every 30 s. A test runs inside this call."""
        now = self.clock()
        if self.stepped is None or not 0 <= now - self.stepped <= WAKE_GAP:
            self.not_before = now + START_DELAY  # just started, or woke: let the network settle
        self.stepped = now
        if now < self.not_before or not self._due(now):
            return
        try:
            blocked = self.blocked()
        except Exception as e:
            print("could not check the connection:", type(e).__name__, flush=True)
            blocked = True  # better no test than one on a metered connection
        if blocked:
            self.not_before = now + RETRY
        else:
            self._test(now)
        self.stepped = self.clock()  # the test's own duration is not a sleep

    def _test(self, now):
        self.attempt = now
        self._save()  # first, so that being stopped halfway never causes an extra test
        try:
            found = self.measure()
            self.result = dict({k: found[k] for k in FIELDS}, t=now)
            self.failed = None
        except Exception as e:
            print("speed test failed:", type(e).__name__, flush=True)
            self.failed = now
        self._save()
        self.published = self._section()


def parse_network_quality(text):
    """The figures from `networkQuality -c`, which gives bits per second."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a result")
    down, up, ping = data.get("dl_throughput"), data.get("ul_throughput"), data.get("base_rtt")
    if not (_number(down) and _number(up) and down > 0 and up > 0):
        raise ValueError("no throughput in the result")
    return {"down": round(down / 1e6, 2), "up": round(up / 1e6, 2),
            "ping": round(ping, 1) if _number(ping) else None, "server": None}


def network_quality(path=NETWORK_QUALITY):
    return parse_network_quality(subprocess.run([path, "-c"], capture_output=True, text=True,
                                                errors="replace", timeout=TIMEOUT, check=True).stdout)


def parse_hotspot(netstat):
    """Whether the main route (the first that is not a VPN's) goes through an iPhone hotspot."""
    for line in netstat.splitlines():
        f = line.split()
        if len(f) >= 4 and f[0] == "default" and not f[3].startswith(VPN_INTERFACES):
            return f[1] == HOTSPOT_GATEWAY
    return False


def on_hotspot():
    return parse_hotspot(subprocess.run(["/usr/sbin/netstat", "-rn", "-f", "inet"], capture_output=True,
                                        text=True, errors="replace", timeout=15, check=True).stdout)
