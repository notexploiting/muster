"""The server's own internet speed test, made with librespeed-cli.

No sharing or telemetry option is ever passed: without one, librespeed-cli sends its results
nowhere. Its report includes this connection's public address, which is dropped here."""
import json, os, re, subprocess, time
from pathlib import Path

from agent.speed import INTERVAL, TIMEOUT, SpeedTester

BINARY = "/usr/local/bin/librespeed-cli"
SAME_SERVER_LIMIT = 60  # leaves time to try another server if the remembered one hangs
LINE = re.compile(r"^(\d+): (.*) \((\S+?)\)(?:\s+\[Sponsor: .*\])?\s*$")


def parse_report(text):
    """The figures from `librespeed-cli --json`, which gives Mbps."""
    data = json.loads(text)
    try:
        first = data[0]
        down, up = first["download"], first["upload"]
        server = first.get("server") or {}
        if not (down > 0 and up > 0):
            raise ValueError("no throughput in the result")
        return {"down": down, "up": up, "ping": first.get("ping"),
                "server": server.get("name"), "url": server.get("url")}
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError("not a result (%s)" % type(e).__name__)


def parse_list(text):
    """(id, name, address) for each server `librespeed-cli --list` prints."""
    found = (LINE.match(line) for line in text.splitlines())
    return [(int(m.group(1)), m.group(2), m.group(3)) for m in found if m]


class Librespeed:
    """Keeps to one test server, so that results compare over time."""

    def __init__(self, memory_path, server_id=None, run=subprocess.run, binary=BINARY, clock=time.monotonic):
        self.memory, self.server_id = Path(memory_path), server_id
        self.run, self.binary, self.clock = run, binary, clock

    def measure(self):
        end = self.clock() + TIMEOUT
        if self.server_id is not None:
            return self._test(end, self.server_id)
        known = self._recall()
        if known:
            try:
                listed = parse_list(self._call(["--list", "--secure"], end, 30))
                same = [i for i, name, url in listed if (name, url) == known]
                if same:
                    return self._test(end, same[0], SAME_SERVER_LIMIT)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
                print("speed test server failed, picking another:", type(e).__name__, flush=True)
        found = self._test(end)
        self._remember(found)
        return found

    def _test(self, end, server_id=None, limit=TIMEOUT):
        args = ["--json", "--secure", "--no-icmp", "--duration", "10"]
        if server_id is not None:
            args += ["--server", str(server_id)]
        return parse_report(self._call(args, end, limit))

    def _call(self, args, end, limit):
        left = end - self.clock()
        if left <= 0:
            raise RuntimeError("the speed test ran out of time")
        done = self.run([self.binary] + args, capture_output=True, text=True, errors="replace",
                        timeout=min(left, limit))
        if done.returncode:  # its output may name the public address, so it is not repeated
            raise RuntimeError("librespeed-cli exited with %d" % done.returncode)
        return done.stdout

    def _recall(self):
        try:
            data = json.loads(self.memory.read_text())
            known = data["name"], data["url"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return known if all(isinstance(x, str) for x in known) else None

    def _remember(self, found):
        temp = self.memory.with_name(self.memory.name + ".new")
        try:
            temp.write_text(json.dumps({"name": found["server"], "url": found["url"]}))
            os.replace(temp, self.memory)
        except OSError as e:
            print("could not remember the speed test server:", e, flush=True)


def make_tester(data_dir, env, binary=BINARY):
    """The server's speed test as set in `env`, or None if it is off or the tool is missing."""
    if not os.path.exists(binary):
        return None
    interval = INTERVAL
    hours = (env.get("MUSTER_SPEEDTEST_HOURS") or "").strip()
    if hours:
        if re.fullmatch(r"[0-9]{1,4}", hours):
            interval = int(hours) * 3600
        else:
            print("MUSTER_SPEEDTEST_HOURS is not a number of hours; using 6", flush=True)
    if not interval:
        return None
    server_id = (env.get("MUSTER_SPEEDTEST_SERVER") or "").strip()
    if server_id and not re.fullmatch(r"[0-9]{1,9}", server_id):
        print("MUSTER_SPEEDTEST_SERVER is not a server number; picking one automatically", flush=True)
        server_id = ""
    tool = Librespeed(Path(data_dir) / "speed-server.json", int(server_id) if server_id else None, binary=binary)
    return SpeedTester(Path(data_dir) / "speed.json", tool.measure, interval=interval)
