"""Turn hardware reports into a small, comparable inventory and battery readings."""
import re


def _text(value):
    if isinstance(value, str):
        return " ".join(value.encode("utf-8", "ignore").decode().split())[:120] or None


def battery(hardware):
    """Health readings only. The fast report's charge percentage is unrelated."""
    health = hardware.get("battery")
    if not isinstance(health, dict):
        return None
    capacity = health.get("capacity")
    if isinstance(capacity, str):
        match = re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,2})?)\s*%?", capacity.strip())
        capacity = float(match[1]) if match else None
    if type(capacity) not in (int, float) or not 0 < capacity <= 100:
        capacity = None
    cycles = health.get("cycles")
    if isinstance(cycles, str) and re.fullmatch(r"[0-9]{1,6}", cycles.strip()):
        cycles = int(cycles)
    if type(cycles) is not int or not 0 <= cycles < 1000000:
        cycles = None
    if capacity is not None or cycles is not None:
        return capacity, cycles


def _inventory(items, drives):
    """Ignore enumeration order, keep identical devices and skip incomplete lists."""
    if not isinstance(items, list) or len(items) > 64:
        return None
    names = []
    for item in items:
        if not isinstance(item, dict):
            return None
        name = _text(item.get("name"))
        if not name:
            return None
        if drives:
            size = item.get("size")
            if type(size) not in (int, float) or not 0 < size < 2 ** 63:
                return None
            name += " (%g GB)" % (size / 1e9)
        elif name == "spdisplays_display":
            name = "Built-in display"
        names.append(name)
    return sorted(names)


def changes(previous, hardware):
    """Compare only known facts. Missing readings leave the last good value intact."""
    current = previous.copy()
    events = []

    def track(key, label, value, announce=True):
        if value is None:
            return
        old = previous.get(key)
        if announce and old is not None and old != value:
            events.append("%s changed from %s to %s" % (label, old, value))
        current[key] = value

    mac = _text(hardware.get("macos"))
    system = "macOS " + mac if mac else _text(hardware.get("os"))
    track("os", "Operating system", system)
    track("build", "OS build", _text(hardware.get("build")), system == previous.get("os"))
    if not system and "os" not in previous:
        track("kernel", "Kernel", _text(hardware.get("kernel")))
    memory = hardware.get("memory")
    if type(memory) in (int, float) and 0 < memory < 2 ** 63:
        # Available physical memory on a server can vary slightly between boots.
        track("memory", "Memory", "%d GB" % round(memory / 2 ** 30))
    health = hardware.get("battery")
    if isinstance(health, dict):
        track("condition", "Battery condition", _text(health.get("condition")))
    for key, label in (("drives", "Drives"), ("displays", "Displays")):
        names = _inventory(hardware.get(key), key == "drives")
        if names is not None:
            track(key, label, ", ".join(names) or "none")
    return current, events
