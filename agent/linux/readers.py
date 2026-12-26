"""Unprivileged Linux readings shared with the hub's local collector."""
import glob, os, re, time

from agent import sensors
from agent.collect import Absent

CHIP_SENSORS = ("coretemp", "k10temp", "cpu_thermal")
SKIP = ("lo", "docker", "veth", "br-")


def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return None


def cpu_times(stat):
    """(user, system, idle) jiffies since boot, from /proc/stat."""
    v = [int(x) for x in re.search(r"^cpu\s+(.*)$", stat, re.M).group(1).split()]
    v += [0] * (7 - len(v))
    return v[0] + v[1], v[2] + v[5] + v[6], v[3] + v[4]


def cpu_percent(prev, cur):
    delta = [b - a for a, b in zip(prev, cur)]
    total = sum(delta)
    if total <= 0:
        return None
    user, system = (round(100 * d / total, 1) for d in delta[:2])
    return {"user": user, "system": system, "busy": round(100 * (delta[0] + delta[1]) / total, 1)}


def parse_meminfo(text):
    kb = {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB", text, re.M)}
    total = kb["MemTotal"]
    available = kb.get("MemAvailable", kb.get("MemFree", 0) + kb.get("Cached", 0) + kb.get("Buffers", 0))
    return {"total": total, "used": total - available, "free_pct": int(available * 100 / total),
            "cached": kb.get("Cached"), "swap_total": kb.get("SwapTotal", 0),
            "swap_used": kb.get("SwapTotal", 0) - kb.get("SwapFree", 0)}


def parse_net_dev(text, now, last):
    rows = []
    for line in text.splitlines():
        name, colon, rest = line.partition(":")
        name, fields = name.strip(), rest.split()
        if not colon or len(fields) < 9 or name == "lo" or name.startswith(SKIP[1:]):
            continue
        got, sent = int(fields[0]), int(fields[8])
        before, last[name] = last.get(name), (now, got, sent)
        dt = now - before[0] if before else 0
        rows.append({"device": name, "label": name, "ip": None,
                     "down": max(0, got - before[1]) / dt if dt else None,
                     "up": max(0, sent - before[2]) / dt if dt else None,
                     "received": got, "sent": sent})
    return rows


def read_temps(hwmon_root):
    chip, readings = [], []
    seen = set()
    for device in glob.glob(os.path.join(hwmon_root, "hwmon*")):
        device_name = (_read(os.path.join(device, "name")) or "").strip()
        for folder in (device, os.path.join(device, "device")):
            name = device_name
            if folder != device:
                name = (_read(os.path.join(folder, "name")) or "").strip() or device_name
            for path in glob.glob(os.path.join(folder, "temp*_input")):
                source = os.path.realpath(path)
                if source in seen:
                    continue
                try:
                    value = int(_read(path)) / 1000
                except (TypeError, ValueError, OverflowError):
                    continue
                seen.add(source)
                stem = path[:-len("_input")]
                label = (_read(stem + "_label") or "").strip()
                fallback = (name or os.path.basename(device)) + " " + os.path.basename(stem)
                readings.append([label or fallback, value])
                if name in CHIP_SENSORS:
                    chip.append(value)
    if not readings:
        return None
    return {"chip_max": max(chip) if chip else None,
            "chip_avg": round(sum(chip) / len(chip), 1) if chip else None,
            "ssd": None, "warning": False, "sensors": sensors.clean(readings)}


class LinuxCollector:
    def __init__(self, proc="/proc", net_dev=None, hwmon="/sys/class/hwmon",
                 volume="/", os_release="/etc/os-release"):
        self.proc, self.hwmon, self.volume = proc, hwmon, volume
        self.net_dev = net_dev or os.path.join(proc, "net/dev")
        self.os_release = os_release
        self.cpu_before, self.net_last = None, {}

    def _proc(self, name):
        return _read(os.path.join(self.proc, name))

    def _cpu(self):
        stat = self._proc("stat")
        times = cpu_times(stat)
        before, self.cpu_before = self.cpu_before, times
        usage = before and cpu_percent(before, times)
        if usage:
            load = self._proc("loadavg")
            if load:
                usage.update(load=[float(x) for x in load.split()[:3]],
                             cores=len(re.findall(r"^cpu\d+ ", stat, re.M)))
        return usage

    def _memory(self):
        return parse_meminfo(self._proc("meminfo"))

    def _uptime(self):
        return {"boot": int(time.time() - float(self._proc("uptime").split()[0]))}

    def _network(self):
        return parse_net_dev(_read(self.net_dev) or "", time.monotonic(), self.net_last)

    def _disk(self):
        s = os.statvfs(self.volume)
        return {"total": s.f_blocks * s.f_frsize, "free": s.f_bavail * s.f_frsize}

    def _hardware(self):
        info = self._proc("cpuinfo") or ""
        threads = len(re.findall(r"^processor\s*:", info, re.M))
        cores = set(zip(re.findall(r"^physical id\s*:\s*(\d+)", info, re.M),
                        re.findall(r"^core id\s*:\s*(\d+)", info, re.M)))
        chip = re.search(r"^model name\s*:\s*(.+)$", info, re.M)
        release = self._proc("sys/kernel/osrelease")
        return {"chip": chip.group(1).strip() if chip else None, "cores": len(cores) or threads,
                "threads": threads, "memory": parse_meminfo(self._proc("meminfo"))["total"],
                "kernel": release and "Linux " + release.strip(), "arch": os.uname().machine}

    def hardware(self):
        info = self._hardware()
        match = re.search(r"^PRETTY_NAME=(.*)$", _read(self.os_release) or "", re.M)
        info.update(platform="linux", os=match.group(1).strip().strip("\"'") if match else "Linux")
        return info

    def parts(self):
        def optional(read):
            def sample():
                value = read()
                if not value:
                    raise Absent()
                return value
            return sample

        fast = {"cpu": optional(self._cpu), "memory": self._memory, "uptime": self._uptime,
                "temps": optional(lambda: read_temps(self.hwmon)), "network": optional(self._network)}
        return fast, {"disk": self._disk}, {"hardware": self.hardware}
