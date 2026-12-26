"""One-minute averages and peaks kept while the hub cannot be reached."""
import json, os
from pathlib import Path

from agent.metrics import METRICS


class Spool:
    def __init__(self, path, limit=1440):
        self.path, self.limit = Path(path), limit
        self.minutes = {}  # minute start -> {"n": samples, "sum": {...}, "count": {...}, "max": {...}}
        try:
            for start, b in json.loads(self.path.read_text()).items():
                self.minutes[int(start)] = {
                    "n": int(b["n"]),
                    "sum": {m: float(b["sum"][m]) for m in METRICS},
                    "count": {m: int(b["count"][m]) for m in METRICS},
                    # Saved by an older agent without peaks: those minutes use their average.
                    "max": {m: None if b.get("max", {}).get(m) is None else float(b["max"][m]) for m in METRICS}}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.minutes = {}  # missing, or cut short by a power failure

    def add(self, t, values):
        start = int(t) - int(t) % 60
        new = start not in self.minutes
        if new:
            self.minutes[start] = {"n": 0, "sum": dict.fromkeys(METRICS, 0), "count": dict.fromkeys(METRICS, 0),
                                  "max": dict.fromkeys(METRICS)}
        bucket = self.minutes[start]
        bucket["n"] += 1
        for m in METRICS:
            if values.get(m) is not None:
                bucket["sum"][m] += values[m]
                bucket["count"][m] += 1
                top = bucket["max"][m]
                bucket["max"][m] = values[m] if top is None else max(top, values[m])
        if new:
            for old in sorted(self.minutes)[:-self.limit]:
                del self.minutes[old]
            self._save()

    def batch(self, size=200):
        out = []
        for start in sorted(self.minutes)[:size]:
            b = self.minutes[start]
            item = {"t": start, "n": b["n"]}
            for m in METRICS:
                item[m] = b["sum"][m] / b["count"][m] if b["count"][m] else None
            for m in METRICS:
                item[m + "_max"] = item[m] if b["max"][m] is None else b["max"][m]
            out.append(item)
        return out

    def ack(self, items):
        if items:
            for item in items:
                self.minutes.pop(item["t"], None)
            self._save()

    def _save(self):
        temp = self.path.with_name(self.path.name + ".new")
        try:
            temp.write_text(json.dumps(self.minutes))
            os.replace(temp, self.path)
        except OSError as e:
            print("could not save the backlog:", e, flush=True)
