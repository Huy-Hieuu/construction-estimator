"""Presentation units only; rule inputs and purchase rounding retain their original units."""

import re

from estimator.engine.units import convert


class DisplayUnits:
    def __init__(self, system: str = "us"):
        self.system = "metric" if system == "metric" else "us"
        self.length = "m" if self.system == "metric" else "ft"
        self.area = "m2" if self.system == "metric" else "ft2"

    def unit(self, unit: str | None) -> str:
        mapping = ({"m": "ft", "cm": "in", "mm": "in", "L": "gal", "kg": "lb"}
                   if self.system == "us" else {"ft": "m", "in": "mm", "gal": "L", "lb": "kg"})
        return re.sub(r"[A-Za-z]+", lambda m: mapping.get(m[0], m[0]), unit or "")

    def value(self, value, unit: str | None):
        if isinstance(value, bool) or not isinstance(value, int | float) or not unit:
            return value
        target = self.unit(unit)
        return value if target == unit else convert(value, unit, target)

    def price(self, value: float, unit: str) -> float:
        target = self.unit(unit)
        return value if target == unit else value / convert(1, unit, target)

    def label(self, unit: str | None) -> str:
        return self.unit(unit).replace("2", "²").replace("3", "³")
