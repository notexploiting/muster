"""Read-only readings from this PC. Quick ones call Windows directly; GPU, network and hardware
come from the PowerShell helper. A reader with nothing to say returns None and is left out.
Serial numbers and hardware IDs are never read here."""
import ctypes, os, re, shutil, time

from agent.collect import Absent

HEALTH = {0: "Healthy", 1: "Warning", 2: "Unhealthy"}
# What some PC makers leave where the maker and model belong.
UNNAMED = ("system manufacturer", "system product name", "to be filled by o.e.m.", "default string")


def cpu_percent(prev, cur):
    """Use between two (idle, kernel, user) times. Windows counts idle time as part of kernel."""
    if prev is None:
        return None
    idle, kernel, user = (b - a for a, b in zip(prev, cur))
    total = kernel + user
    if total <= 0:
        return None

    def share(part):
        return round(100 * max(0, part) / total, 1)
    return {"user": share(user), "system": share(kernel - idle), "busy": share(total - idle)}


def parse_memory(total, available):
    return {"total": total, "used": total - available, "free_pct": int(available * 100 / total)}


def parse_gpu(engines, memory):
    """The busiest adapter. An engine's use is the sum over processes; an adapter's is its busiest engine."""
    use = {}  # adapter -> engine -> percent
    for row in engines or []:
        found = re.search(r"(luid_.+?_phys_\d+)_eng_(\d+)_", str(row.get("Name")), re.I)
        if found:
            adapter = use.setdefault(found.group(1).lower(), {})
            adapter[found.group(2)] = adapter.get(found.group(2), 0) + (row.get("UtilizationPercentage") or 0)
    if not use:
        return None
    held = {}
    for row in memory or []:
        found = re.search(r"luid_.+?_phys_\d+", str(row.get("Name")), re.I)
        if found:
            held[found.group(0).lower()] = (row.get("DedicatedUsage") or 0) + (row.get("SharedUsage") or 0)
    busy, mem = max(((min(100, max(engine.values())), held.get(name)) for name, engine in use.items()),
                    key=lambda pair: (pair[0], pair[1] or 0))
    return {"busy": busy, "mem": mem}


def parse_network(rows, now, last):
    """`last` keeps the previous byte counts between calls, so that rates can be worked out."""
    out = []
    for row in rows or []:
        device, got, sent = row["name"], int(row["received"]), int(row["sent"])
        before, last[device] = last.get(device), (now, got, sent)
        dt = now - before[0] if before else 0
        out.append({"device": device, "label": "Tailscale" if device == "Tailscale" else device,
                    "ip": row.get("ip"),
                    "down": max(0, got - before[1]) / dt if dt > 0 else None,
                    "up": max(0, sent - before[2]) / dt if dt > 0 else None,
                    "received": got, "sent": sent})
    return out


def parse_battery(ac, percent, flag):
    """From GetSystemPowerStatus. 255 means unknown; flag 128 means there is no battery."""
    source = {0: "Battery Power", 1: "AC Power"}.get(ac)
    present = flag == 255 or not flag & 128
    percent = percent if present and percent <= 100 else None
    if source is None and percent is None:
        return None
    state = None
    if percent is not None:
        state = "charging" if flag != 255 and flag & 8 else "discharging" if ac == 0 else None
    return {"source": source, "percent": percent, "state": state, "remaining": None}


def build_hardware(raw):
    """Fixed facts about this PC. Only the fields named here leave the machine."""
    def text(value):
        return value.strip() or None if isinstance(value, str) else None

    named = [text(raw.get(k)) for k in ("maker", "model")]
    named = [n for n in named if n and n.lower() not in UNNAMED]
    system = text(raw.get("os"))
    if system:
        system = " ".join(filter(None, (system.replace("Microsoft ", ""), text(raw.get("version")))))
    return {"platform": "windows", "product": " ".join(named) or None, "chip": text(raw.get("chip")),
            "cores": raw.get("cores"), "threads": raw.get("threads"), "memory": raw.get("memory"),
            "arch": text(raw.get("arch")), "os": system, "build": text(raw.get("build")),
            "graphics": [g for g in map(text, raw.get("graphics") or []) if g],
            "drives": [{"name": text(d.get("name")), "size": d.get("size"), "smart": HEALTH.get(d.get("health"))}
                       for d in raw.get("drives") or []],
            "unified": False}


def _times():
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, (idle, kernel, user))):
        raise OSError("GetSystemTimes failed")
    return idle.value, kernel.value, user.value


def _cpu():
    before = [None]

    def read():
        times = _times()
        previous, before[0] = before[0], times
        usage = cpu_percent(previous, times)
        if usage:
            usage["cores"] = os.cpu_count()
        return usage
    return read


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + \
        [(name, ctypes.c_uint64) for name in ("total", "available", "total_page", "available_page",
                                              "total_virtual", "available_virtual", "extended")]


def memory():
    status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    return parse_memory(status.total, status.available)


class _PowerStatus(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ubyte) for name in ("ac", "flag", "percent", "saver")] + \
        [(name, ctypes.c_uint32) for name in ("seconds", "full_seconds")]


def battery():
    status = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError("GetSystemPowerStatus failed")
    return parse_battery(status.ac, status.percent, status.flag)


def uptime():
    ticks = ctypes.windll.kernel32.GetTickCount64
    ticks.restype = ctypes.c_uint64
    return {"boot": int(time.time() - ticks() / 1000)}


def disk():
    d = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    return {"total": d.total, "free": d.free}


def _optional(read):
    def run():
        value = read()
        if value is None:
            raise Absent()
        return value
    return run


def fast_parts(helper=None):
    last, seen = {}, [None, None]  # byte counts; the time of the sample worked out last, and its rows

    def sample():
        return (helper.latest() if helper else None) or {}

    def gpu():
        part = sample().get("gpu") or {}
        return parse_gpu(part.get("engines"), part.get("memory"))

    def network():
        latest = sample()
        if "network" not in latest:
            return None
        if latest.get("at") != seen[0]:
            seen[:] = latest.get("at"), parse_network(latest["network"], latest.get("at") or 0, last)
        return seen[1]

    readers = {"cpu": _cpu(), "memory": memory, "gpu": gpu, "network": network, "battery": battery,
               "uptime": uptime}
    return {name: _optional(read) for name, read in readers.items()}


def slow_parts():
    return {"disk": disk}


def hardware_parts(helper=None):
    return {"hardware": lambda: build_hardware(helper.once("hardware"))}
