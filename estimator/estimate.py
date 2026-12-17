"""The pipeline: building model -> surfaces -> rule sets per trade -> quantities -> priced cost sheets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

import estimator.trades  # noqa: F401  (registers trade plug-ins before rule sets are loaded)
from estimator.engine.ruleset import RuleSet, load_ruleset
from estimator.engine.runner import Item, RunResult, run
from estimator.model import Building, Issue
from estimator.pricing import CostSheet, PriceBook, cost_sheet, load_pricebook
from estimator.surfaces import Surfaces, derive_surfaces

# shortcut: rule files are read from the repo checkout; package them when the app is installed elsewhere.
RULES_DIR = Path(__file__).resolve().parents[1] / "rules"
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "samples"
TRADES = ("paint", "drywall")


class Estimate(BaseModel):
    building: Building
    surfaces: Surfaces
    runs: dict[str, RunResult]
    sheets: dict[str, CostSheet]
    issues: list[Issue]

    @property
    def currency(self) -> str:
        return next(iter(self.sheets.values())).currency

    @property
    def total(self) -> float:
        return sum(s.total for s in self.sheets.values())


def load_rulesets(rules_dir: Path = RULES_DIR) -> dict[str, RuleSet]:
    return {t: load_ruleset(rules_dir / f"{t}.yaml") for t in TRADES}


def load_default_pricebook(rules_dir: Path = RULES_DIR) -> PriceBook:
    return load_pricebook(rules_dir / "prices.yaml")


def collections(s: Surfaces) -> dict[str, list[Item]]:
    """The item collections every rule set can read, built from the derived surfaces."""
    return {
        "wall_faces": [Item(id=f.id, label=f.label, source_ids=f.source_ids, payload=f, fields={
            "length": f.length, "height": f.height, "gross_area": f.gross_area,
            "opening_area": f.opening_area, "exterior": f.exterior}) for f in s.wall_faces],
        "ceilings": [Item(id=c.id, label=c.label, source_ids=c.source_ids, payload=c, fields={
            "area": c.area, "width": c.width, "length": c.length}) for c in s.ceilings],
    }


def estimate(building: Building, rulesets: dict[str, RuleSet], book: PriceBook,
             overrides: dict[str, dict[str, Any]] | None = None,
             price_overrides: dict[str, float] | None = None) -> Estimate:
    surfaces = derive_surfaces(building)
    items = collections(surfaces)
    runs = {t: run(rs, items, (overrides or {}).get(t)) for t, rs in rulesets.items()}
    sheets = {t: cost_sheet(r, book, price_overrides) for t, r in runs.items()}
    issues = [*building.issues, *surfaces.issues, *(i for r in runs.values() for i in r.issues)]
    return Estimate(building=building, surfaces=surfaces, runs=runs, sheets=sheets, issues=issues)
