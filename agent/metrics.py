"""The four values kept as history. Shared by the agent and the hub."""

METRICS = ("cpu", "gpu", "ram", "temp")
_PATHS = {"cpu": ("cpu", "busy"), "gpu": ("gpu", "busy"),
          "ram": ("memory", "used"), "temp": ("temps", "chip_max")}
_LIMITS = {"cpu": (0, 100), "gpu": (0, 100), "ram": (0, 2 ** 60), "temp": (-20, 150)}


def valid(name, value):
    """The value if it is a number in range for that metric, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    low, high = _LIMITS[name]
    return value if low <= value <= high else None  # NaN fails both comparisons


def metrics(fast):
    out = {}
    for name, (section, key) in _PATHS.items():
        part = fast.get(section) if isinstance(fast, dict) else None
        out[name] = valid(name, part.get(key)) if isinstance(part, dict) else None
    return out
