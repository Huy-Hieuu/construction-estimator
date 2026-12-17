"""Rule set schema, loading and static validation.

A rule set is a versioned YAML data file owned by trade experts. It declares
parameters, the item collections it reads, per-item rules, optional plug-in
steps, total rules and the material outputs that become cost lines. The engine
knows nothing about any trade; it only checks that every name a formula uses is
defined and that the rules form no cycle, then runs them in dependency order.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from estimator.engine import units
from estimator.engine.expr import Expr, ExprError

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class RuleSetError(ValueError):
    pass


@dataclass(frozen=True)
class Plugin:
    """A registered non-formula step (e.g. a geometric layout) that rules can read from."""

    name: str
    outputs: dict[str, str | None]  # output name -> unit
    fn: Callable[..., Any]


PLUGINS: dict[str, Plugin] = {}


def register_plugin(plugin: Plugin) -> Plugin:
    PLUGINS[plugin.name] = plugin
    return plugin


class Param(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: bool | int | float | str
    unit: str | None = None  # the unit `value` is written in
    to: str | None = None  # the unit formulas see; defaults to `unit`
    choices: list[str] | None = None
    min: float | None = None
    max: float | None = None
    label: str = ""

    def coerce(self, name: str, raw: Any) -> bool | float | str:
        """Validate a value (from YAML or a UI form) against this parameter's type and bounds."""
        if isinstance(self.value, bool):
            if isinstance(raw, str):
                if raw.lower() not in ("true", "false", "on", "off", "1", "0"):
                    raise RuleSetError(f"parameter '{name}': '{raw}' is not true/false")
                return raw.lower() in ("true", "on", "1")
            return bool(raw)
        if isinstance(self.value, str):
            if self.choices is not None and raw not in self.choices:
                raise RuleSetError(f"parameter '{name}': '{raw}' is not one of {self.choices}")
            return str(raw)
        try:
            v = float(raw)
        except (TypeError, ValueError):
            raise RuleSetError(f"parameter '{name}': '{raw}' is not a number") from None
        if v != v or v in (float("inf"), float("-inf")):
            raise RuleSetError(f"parameter '{name}': '{raw}' is not a finite number")
        if self.min is not None and v < self.min or self.max is not None and v > self.max:
            raise RuleSetError(f"parameter '{name}': {v:g} outside [{self.min}, {self.max}]")
        return v

    def to_formula_unit(self, value: Any) -> Any:
        if isinstance(value, float) and self.unit and self.to and self.to != self.unit:
            return units.convert(value, self.unit, self.to)
        return value

    @property
    def formula_unit(self) -> str | None:
        return self.to or self.unit


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    id: str
    formula: str
    unit: str | None = None
    label: str = ""
    when: str | None = None
    otherwise: bool | int | float | str = Field(0, alias="else")  # value when `when` is false


class ItemStage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    where: str | None = None
    rules: list[Rule] = []


class PluginUse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: str
    collections: list[str]
    params: list[str] = []


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid")
    material: str
    label: str = ""
    net: str
    purchase: str
    unit: str


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    version: str
    title: str
    status: str = "UNVALIDATED"
    description: str = ""
    parameters: dict[str, Param] = {}
    inputs: dict[str, list[str]] = {}
    items: dict[str, ItemStage] = {}
    plugins: dict[str, PluginUse] = {}
    rules: list[Rule] = []
    outputs: list[Output] = []

    _exprs: dict[str, Expr] = PrivateAttr(default_factory=dict)
    _item_order: dict[str, list[Rule]] = PrivateAttr(default_factory=dict)
    _order: list[Rule] = PrivateAttr(default_factory=list)

    def expr(self, source: str) -> Expr:
        return self._exprs[source]

    def item_rules(self, collection: str) -> list[Rule]:
        return self._item_order.get(collection, [])

    @property
    def ordered_rules(self) -> list[Rule]:
        return self._order

    def plugin_unit(self, name: str) -> str | None:
        base, _, out = name.partition(".")
        return PLUGINS[self.plugins[base].use].outputs[out]


def load_ruleset(path: Path | str) -> RuleSet:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise RuleSetError(f"{path.name}: invalid YAML: {e}") from None
    return parse_ruleset(data, path.name)


def parse_ruleset(data: Any, origin: str = "rule set") -> RuleSet:
    try:
        rs = RuleSet.model_validate(data)
    except ValidationError as e:
        raise RuleSetError(f"{origin}: {e}") from None
    try:
        _validate(rs)
    except (RuleSetError, ExprError, units.UnitError) as e:
        raise RuleSetError(f"{origin} ({rs.id} {rs.version}): {e}") from None
    return rs


def _validate(rs: RuleSet) -> None:
    for name, p in rs.parameters.items():
        _ident(name, "parameter")
        p.coerce(name, p.value)
        if p.to and not p.unit:
            raise RuleSetError(f"parameter '{name}' has 'to' without 'unit'")
        if p.unit and p.formula_unit:
            units.convert(1.0, p.unit, p.formula_unit)  # raises on incompatible units
    params = set(rs.parameters)

    for coll, fields in rs.inputs.items():
        _ident(coll, "collection")
        for f in fields:
            _ident(f, f"field of {coll}")
    for coll in rs.items:
        if coll not in rs.inputs:
            raise RuleSetError(f"items stage '{coll}' is not a declared input collection")
    for name in [*rs.inputs, *rs.plugins]:
        if name in params:
            raise RuleSetError(f"'{name}' is both a parameter and a collection/plug-in")

    # Item stage: per collection, names = params + item fields + earlier item rules.
    item_names: dict[str, set[str]] = {}
    for coll, fields in rs.inputs.items():
        stage = rs.items.get(coll, ItemStage())
        known = params | set(fields)
        if stage.where:
            _check_names(rs, stage.where, known, f"items.{coll}.where")
        rules = _unique(stage.rules, known, f"items.{coll}")
        rs._item_order[coll] = _order(rs, rules, known, f"items.{coll}")
        item_names[coll] = set(fields) | {r.id for r in rules}

    for name, use in rs.plugins.items():
        _ident(name, "plug-in")
        if use.use not in PLUGINS:
            raise RuleSetError(f"plug-in '{name}' uses unknown step '{use.use}'")
        for c in use.collections:
            if c not in rs.inputs:
                raise RuleSetError(f"plug-in '{name}' reads unknown collection '{c}'")
        for p in use.params:
            if p not in params:
                raise RuleSetError(f"plug-in '{name}' reads unknown parameter '{p}'")

    # Total stage: params + collection.field lists + plug-in outputs + other total rules.
    known = params | {f"{c}.{f}" for c, names in item_names.items() for f in names}
    known |= {f"{n}.{o}" for n, u in rs.plugins.items() for o in PLUGINS[u.use].outputs}
    rules = _unique(rs.rules, known | set(rs.inputs) | set(rs.plugins), "rules")
    rs._order = _order(rs, rules, known, "rules")

    total_ids = {r.id for r in rules}
    for out in rs.outputs:
        for ref in (out.net, out.purchase):
            if ref not in total_ids:
                raise RuleSetError(f"output '{out.material}' references unknown rule '{ref}'")
        units.parse(out.unit)


def _ident(name: str, what: str) -> None:
    if not _IDENT.match(name):
        raise RuleSetError(f"{what} name '{name}' must be lower_snake_case")


def _unique(rules: list[Rule], taken: set[str], where: str) -> list[Rule]:
    seen: set[str] = set()
    for r in rules:
        _ident(r.id, f"rule in {where}")
        if r.id in seen or r.id in taken:
            raise RuleSetError(f"{where}: rule id '{r.id}' is defined twice or shadows an input/parameter")
        seen.add(r.id)
        if r.unit:
            units.parse(r.unit)
    return rules


def _check_names(rs: RuleSet, source: str, known: Iterable[str], where: str) -> Expr:
    expr = rs._exprs.get(source) or Expr(source)
    rs._exprs[source] = expr
    unknown = sorted(expr.names - set(known))
    if unknown:
        raise RuleSetError(f"{where}: '{source}' uses undefined name(s) {unknown}")
    return expr


def _order(rs: RuleSet, rules: list[Rule], known: set[str], where: str) -> list[Rule]:
    """Topologically sort rules by the names their formulas use; reject cycles with their path."""
    by_id = {r.id: r for r in rules}
    deps: dict[str, list[str]] = {}
    for r in rules:
        names: set[str] = set()
        for src in (r.formula, r.when):
            if src:
                names |= _check_names(rs, src, known | set(by_id), f"{where}.{r.id}").names
        deps[r.id] = sorted(n for n in names if n in by_id)
    order: list[Rule] = []
    state: dict[str, int] = {}  # 1 = visiting, 2 = done

    def visit(rid: str, path: list[str]) -> None:
        if state.get(rid) == 2:
            return
        if state.get(rid) == 1:
            cycle = path[path.index(rid):] + [rid]
            raise RuleSetError(f"{where}: dependency cycle {' -> '.join(cycle)}")
        state[rid] = 1
        for d in deps[rid]:
            visit(d, path + [rid])
        state[rid] = 2
        order.append(by_id[rid])

    for r in rules:  # declaration order breaks ties, so ordering is deterministic
        visit(r.id, [])
    return order
