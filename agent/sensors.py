"""Validation and ordering for current temperature sensor readings."""
import math
import re

LIMIT = 200
NAME = 64


def clean(pairs):
    if not isinstance(pairs, list):
        return []
    readings = []
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2:
            continue
        name, value = pair
        if not isinstance(name, str) or type(value) not in (int, float):
            continue
        name = name.strip()[:NAME]
        try:
            value = float(value)
        except OverflowError:
            continue
        if name and math.isfinite(value):
            readings.append([name, value])

    def order(reading):
        name, value = reading
        parts = [int(part) if part.isdecimal() else part for part in re.split(r"(\d+)", name)]
        return parts, value

    readings.sort(key=order)
    return readings[:LIMIT]
