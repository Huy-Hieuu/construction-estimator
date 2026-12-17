"""Tiny unit system: parse 'ft2/gal', check dimensions, convert by factor.

A unit is a product of base symbols with integer powers, optionally divided by
another such product: 'm', 'm2', 'ft2/gal', 'each/sheet', '%'. Count units
(sheet, box, roll, each, ...) are separate dimensions on purpose, so a rule
cannot silently add sheets to boxes.
"""

from __future__ import annotations

import re
from collections import Counter

# symbol -> (factor to the base unit, base dimension)
_BASE: dict[str, tuple[float, str]] = {
    "m": (1.0, "L"), "mm": (0.001, "L"), "cm": (0.01, "L"), "ft": (0.3048, "L"), "in": (0.0254, "L"),
    "L": (1.0, "V"), "gal": (3.785411784, "V"),
    "kg": (1.0, "M"), "lb": (0.45359237, "M"),
    "1": (1.0, ""), "%": (0.01, ""),
}
_COUNTS = {"each", "sheet", "box", "roll", "bucket", "piece"}
_TOKEN = re.compile(r"^([A-Za-z%1]+?)(\d*)$")


class UnitError(ValueError):
    pass


def parse(unit: str) -> tuple[float, Counter]:
    """Return (factor to base units, dimension exponents) for a unit string."""
    num, _, den = unit.strip().partition("/")
    factor, dims = 1.0, Counter()
    for part, sign in ((num, 1), (den, -1)):
        if not part:
            continue
        for token in part.split("*"):
            m = _TOKEN.match(token.strip())
            if not m:
                raise UnitError(f"bad unit '{unit}'")
            sym, power = m.group(1), int(m.group(2) or 1)
            if sym in _COUNTS:
                f, dim = 1.0, sym
            elif sym in _BASE:
                f, dim = _BASE[sym]
            else:
                raise UnitError(f"unknown unit '{sym}' in '{unit}'")
            factor *= f ** (power * sign)
            if dim:
                dims[dim] += power * sign
    # 'L' (litre) is volume; express it as length^3 so m3 and L convert.
    if dims["V"]:
        factor *= 0.001 ** dims["V"]
        dims["L"] += 3 * dims["V"]
        dims["V"] = 0
    return factor, Counter({k: v for k, v in dims.items() if v})


def convert(value: float, from_unit: str, to_unit: str) -> float:
    f1, d1 = parse(from_unit)
    f2, d2 = parse(to_unit)
    if d1 != d2:
        raise UnitError(f"cannot convert {from_unit} to {to_unit}: different dimensions")
    return value * f1 / f2
