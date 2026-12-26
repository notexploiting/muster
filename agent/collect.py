"""Run a set of readers into one section of a report."""
import time


class Absent(Exception):
    """A reader has nothing to say: its part is left out of the report."""


def collect(parts):
    out = {}
    for name, read in parts.items():
        try:
            out[name] = read()
        except Absent:
            continue
        except Exception as e:  # one broken source must not blank the rest
            out[name] = {"error": type(e).__name__}
    out["at"] = time.time()
    return out
