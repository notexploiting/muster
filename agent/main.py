"""Collect readings and send them to the hub: python3 -m agent.main --home <dir>

The agent accepts no inbound connections. Signed installations check for releases after reporting."""
import argparse, json, os, subprocess, sys, threading, time
from pathlib import Path

if __name__ == "__main__":
    from agent.launcher import run
    sys.exit(run())

from agent import speed, transport
from agent.collect import collect
from agent.metrics import metrics
from agent.spool import Spool

LABEL = "local.muster.agent"
FAST, SLOW, HOURLY = 5, 30, 3600
OCCASIONAL = ("slow", "hardware", "speed")


class Reporter:
    def __init__(self, config, spool, post, version, clock=time.monotonic):
        self.config, self.spool, self.post = config, spool, post
        self.version, self.clock = version, clock
        self.failures, self.next_try, self.problem = 0, 0, None
        self.sent, self.want = {}, set()

    def tick(self, sections):
        """Send the newest readings, or keep them for later. "sent", "spooled" or "removed"."""
        fast = sections["fast"]
        now = self.clock()
        if self.failures and now < self.next_try - 0.5:
            self.spool.add(fast["at"], metrics(fast))
            return "spooled"
        body = {"v": 1, "agent_version": self.version, "fast": fast}
        for name in OCCASIONAL:
            part = sections.get(name)
            if part and (part["at"] != self.sent.get(name) or name in self.want):
                body[name] = part
        backfill = self.spool.batch()
        if backfill:
            body["backfill"] = backfill
        try:
            status, reply = self.post(self.config["url"] + "/api/report", body, self.config["token"])
            self.problem = None if status == 200 else "the hub answered %d" % status
        except OSError as e:
            status, reply, self.problem = None, {}, "cannot reach the hub (%s)" % e
        if status == 410:
            return "removed"
        if status != 200:
            self.failures += 1
            self.next_try = now + min(FAST * 2 ** min(self.failures - 1, 8), 60)
            self.spool.add(fast["at"], metrics(fast))
            self.sent = {}  # the hub may be a fresh one by the time it answers
            return "spooled"
        self.failures = 0
        self.spool.ack(backfill)
        for name in OCCASIONAL:
            if name in body:
                self.sent[name] = body[name]["at"]
        want = reply.get("want")
        self.want = {w for w in want if w in OCCASIONAL} if isinstance(want, list) else set()
        return "sent"


def installed(home):
    """Whether this agent is the one the installer set up to start at login."""
    try:
        return os.path.samefile(home, Path.home() / "Library" / "Application Support" / "Muster")
    except OSError:
        return False


def disable(home):
    """Stop for good after being retired or deleted. The files stay until uninstall.sh."""
    (Path(home) / "removed").write_text("Retired or deleted on the dashboard.\n")
    print("Retired or deleted on the dashboard; stopping", flush=True)
    if sys.platform != "darwin" or not installed(home):
        # Windows and Linux keep their startup entries. Future launches see the marker.
        return
    plist = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
    if plist.exists():
        plist.unlink()
    # This stops the running process, so it comes last.
    subprocess.run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)], capture_output=True)


def send_loop(reporter, sections, home, sleep=time.sleep, updates=None):
    last, problem = None, ""
    while True:
        fast = sections.get("fast")
        if fast and fast["at"] != last:
            last = fast["at"]
            snapshot = dict(sections)
            if updates:
                snapshot["fast"] = dict(fast, agent_update=updates.status())
            result = reporter.tick(snapshot)
            if result == "sent" and updates and updates.reported(reporter.config["url"]):
                print("Restarting to try signed update", flush=True)
                return 1  # launchd or Task Scheduler restarts the installed bootstrap
            if result == "removed":
                disable(home)
                return
            if reporter.problem != problem:  # log changes only, so the log stays small
                problem = reporter.problem
                print(time.strftime("%Y-%m-%d %H:%M:%S"), problem or "sending", flush=True)
        sleep(0.5)


def collector(sections, name, every, parts, clock=time.time, sleep=time.sleep):
    while True:
        started = clock()
        sections[name] = collect(parts)
        # A long sleep timer can pause while a laptop is closed. Check wall time
        # so an overdue hardware reading starts soon after the computer wakes.
        remaining = max(1, started + every - clock())
        while remaining > 0:
            sleep(min(SLOW, remaining))
            remaining = started + every - clock()
            if remaining > every:  # the clock moved back
                break


def parts(home, platform=sys.platform):
    """What to read and how often, importing only this platform's readers."""
    if platform == "linux":
        from agent.linux.readers import LinuxCollector
        fast, slow, hardware = LinuxCollector().parts()
        return [("fast", FAST, fast), ("slow", SLOW, slow), ("hardware", HOURLY, hardware)]
    if platform == "win32":
        from agent.windows import readers
        from agent.windows.helper import Helper
        helper = Helper()
        fast, hardware = readers.fast_parts(helper), readers.hardware_parts(helper)
    else:
        from agent import readers
        fast, hardware = readers.fast_parts(str(Path(home) / "temps")), readers.hardware_parts()
    return [("fast", FAST, fast), ("slow", SLOW, readers.slow_parts()), ("hardware", HOURLY, hardware)]


def open_log(home, platform=sys.platform):
    """On a PC there is no console and no launchd, so output goes to a file."""
    if platform == "win32":
        from agent.windows.log import LogFile
        sys.stdout = sys.stderr = LogFile(Path(home) / "agent.log")


def speed_tester(home, path=speed.NETWORK_QUALITY):
    """The speed test for this Mac, or None where macOS has no tool for it (before macOS 12)."""
    if not os.path.exists(path):
        return None
    return speed.SpeedTester(Path(home) / "speed.json", lambda: speed.network_quality(path),
                             blocked=speed.on_hotspot)


def speed_loop(tester, sections, sleep=time.sleep):
    """Its own thread: a test takes a while and must not delay the readings."""
    def publish():
        part = tester.section()
        if part:
            sections["speed"] = part

    while True:
        publish()  # the saved result goes out without waiting for a new test
        tester.step()
        publish()
        sleep(speed.POLL)


def version():
    try:
        return (Path(__file__).parent / "VERSION").read_text().strip()
    except OSError:
        return "dev"


def main(argv=None, updates=None):
    parser = argparse.ArgumentParser(prog="agent.main")
    parser.add_argument("--home", required=True)
    home = Path(parser.parse_args(argv).home)
    if (home / "removed").exists():
        return 0
    open_log(home)
    config = json.loads((home / "config.json").read_text())
    reporter = Reporter(config, Spool(home / "spool.json"), transport.post, version())
    sections = {}
    for name, every, readings in parts(home):
        threading.Thread(target=collector, args=(sections, name, every, readings), daemon=True).start()
    tester = speed_tester(home) if sys.platform == "darwin" else None
    if tester:
        threading.Thread(target=speed_loop, args=(tester, sections), daemon=True).start()
    return send_loop(reporter, sections, home, updates=updates) or 0
