"""Price book and cost sheets. Prices are applied after quantities, never inside rules."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from estimator.engine import units
from estimator.engine.runner import RunResult


class PriceError(ValueError):
    pass


class PriceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str
    unit: str
    unit_price: float = Field(ge=0)


class PriceBook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    version: str
    currency: str
    status: str = "UNVALIDATED"
    items: dict[str, PriceItem]


class CostLine(BaseModel):
    trade: str
    material: str
    label: str
    description: str | None  # the price book item
    net: float  # quantity before allowance (rule `net` of the output)
    purchase: float  # quantity bought (rule `purchase`)
    unit: str
    unit_price: float | None
    price_unit: str | None
    total: float | None
    net_key: str
    purchase_key: str
    problem: str | None = None

    @property
    def allowance(self) -> float:
        """Waste, damage and rounding up to whole purchase units."""
        return self.purchase - self.net


class CostSheet(BaseModel):
    trade: str
    title: str
    ruleset_version: str
    currency: str
    lines: list[CostLine]

    @property
    def total(self) -> float:
        return sum(line.total or 0.0 for line in self.lines)


def load_pricebook(path: Path) -> PriceBook:
    try:
        return PriceBook.model_validate(yaml.safe_load(path.read_text()))
    except (yaml.YAMLError, ValidationError) as e:
        raise PriceError(f"{path.name}: {e}") from None


def cost_sheet(run: RunResult, book: PriceBook, price_overrides: dict[str, float] | None = None) -> CostSheet:
    lines = []
    for out in run.outputs:
        item = book.items.get(out.material)
        line = dict(trade=run.ruleset, material=out.material, label=out.label, net=out.net,
                    purchase=out.purchase, unit=out.unit, net_key=out.net_key, purchase_key=out.purchase_key,
                    description=None, unit_price=None, price_unit=None, total=None)
        if item is None:
            line["problem"] = f"no price for '{out.material}' in price book {book.id}"
        else:
            price = (price_overrides or {}).get(out.material, item.unit_price)
            line.update(description=item.label, unit_price=price, price_unit=item.unit)
            try:
                line["total"] = units.convert(out.purchase, out.unit, item.unit) * price
            except units.UnitError as e:
                line["problem"] = f"price unit does not match quantity unit: {e}"
        lines.append(CostLine(**line))
    return CostSheet(trade=run.ruleset, title=run.title, ruleset_version=run.version, currency=book.currency,
                     lines=lines)
