"""Run a validated rule set over item collections and record a full calculation trace.

Stages: parameters -> per-item rules (each collection, items filtered by `where`)
-> plug-in steps -> total rules -> outputs. Every value gets a trace entry that
names its rule, rule-set version, formula and the exact inputs it used, with a
reference to each input's own entry, down to the source model element ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from estimator.engine.expr import ExprError
from estimator.engine.ruleset import PLUGINS, Rule, RuleSet, RuleSetError
from estimator.model import Issue


@dataclass
class Item:
    id: str
    label: str
    source_ids: list[str]
    fields: dict[str, Any]
    payload: Any = None  # the domain object, for plug-ins that need geometry


@dataclass
class PluginResult:
    values: dict[str, float]
    detail: Any = None
    issues: list[Issue] = field(default_factory=list)


class ItemRef(BaseModel):
    collection: str
    id: str
    label: str
    source_ids: list[str]


class TraceInput(BaseModel):
    name: str
    value: Any
    unit: str | None = None
    ref: str | None = None  # key of the trace entry that produced this value


class TraceEntry(BaseModel):
    key: str
    kind: Literal["param", "input", "rule", "plugin"]
    name: str
    label: str = ""
    ruleset: str
    version: str
    formula: str | None = None
    value: Any
    unit: str | None = None
    inputs: list[TraceInput] = []
    item: ItemRef | None = None
    note: str | None = None


class OutputQty(BaseModel):
    material: str
    label: str
    net: float
    purchase: float
    unit: str
    net_key: str
    purchase_key: str


class RunResult(BaseModel):
    ruleset: str
    version: str
    title: str
    values: dict[str, Any]
    trace: dict[str, TraceEntry]
    included: dict[str, list[str]]  # collection -> ids of items that passed `where`
    excluded: dict[str, list[str]]
    outputs: list[OutputQty]
    plugin_details: dict[str, Any] = {}
    issues: list[Issue] = []


class RunError(ValueError):
    pass


def run(rs: RuleSet, inputs: dict[str, list[Item]], overrides: dict[str, Any] | None = None) -> RunResult:
    trace: dict[str, TraceEntry] = {}
    unit_of: dict[str, str | None] = {}

    def entry(key: str, **kw: Any) -> None:
        trace[key] = TraceEntry(key=key, ruleset=rs.id, version=rs.version, **kw)

    # Parameters, converted to the unit formulas use.
    params: dict[str, Any] = {}
    for name, p in rs.parameters.items():
        given = p.coerce(name, (overrides or {}).get(name, p.value))
        params[name] = p.to_formula_unit(given)
        unit_of[name] = p.formula_unit
        converted = p.unit and p.formula_unit != p.unit and isinstance(given, float)
        entry(f"param:{name}", kind="param", name=name, label=p.label, value=params[name],
              unit=p.formula_unit,
              inputs=[TraceInput(name="as entered", value=given, unit=p.unit)] if converted else [],
              note="overridden in this project" if name in (overrides or {}) else "rule-set default")

    for name in (overrides or {}):
        if name not in rs.parameters:
            raise RuleSetError(f"unknown parameter '{name}' for rule set {rs.id}")

    def ref_of(name: str) -> str:
        return f"param:{name}" if name in params else name

    # Per-item rules.
    included: dict[str, list[Item]] = {}
    excluded: dict[str, list[str]] = {}
    item_values: dict[str, list[dict[str, Any]]] = {}
    for coll, fields in rs.inputs.items():
        stage = rs.items.get(coll)
        included[coll], excluded[coll], item_values[coll] = [], [], []
        for item in inputs.get(coll, []):
            missing = [f for f in fields if f not in item.fields]
            if missing:
                raise RunError(f"{coll} item '{item.label}' lacks input(s) {missing}")
            env = {**params, **{f: item.fields[f] for f in fields}}
            if stage and stage.where and not _eval(rs, stage.where, env, f"{coll}.where"):
                excluded[coll].append(item.id)
                continue
            ref = ItemRef(collection=coll, id=item.id, label=item.label, source_ids=item.source_ids)
            local = {f: f"{coll}[{item.id}].{f}" for f in fields}
            for f in fields:
                entry(local[f], kind="input", name=f, value=item.fields[f], item=ref,
                      note="measured from the building model")
            for rule in rs.item_rules(coll):
                key = f"{coll}[{item.id}].{rule.id}"
                env[rule.id] = _apply(rs, rule, env, key, entry,
                                      lambda n, local=local: local.get(n) or ref_of(n), unit_of, ref)
                local[rule.id] = key
            included[coll].append(item)
            item_values[coll].append(env)

    # Collection lists for total rules: `wall_faces.net_area` -> [per-item values].
    lists: dict[str, list[Any]] = {}
    list_refs: dict[str, list[str]] = {}
    for coll, envs in item_values.items():
        names = [*rs.inputs[coll], *(r.id for r in rs.item_rules(coll))]
        for n in names:
            lists[f"{coll}.{n}"] = [e[n] for e in envs]
            list_refs[f"{coll}.{n}"] = [f"{coll}[{i.id}].{n}" for i in included[coll]]

    # Plug-in steps.
    plugin_values: dict[str, Any] = {}
    details: dict[str, Any] = {}
    issues: list[Issue] = []
    for name, use in rs.plugins.items():
        plugin = PLUGINS[use.use]
        result = plugin.fn({c: included[c] for c in use.collections}, {p: params[p] for p in use.params})
        details[name] = result.detail
        issues += result.issues
        for out, unit in plugin.outputs.items():
            if out not in result.values:
                raise RunError(f"plug-in {use.use} did not return '{out}'")
            key = f"{name}.{out}"
            plugin_values[key] = result.values[out]
            unit_of[key] = unit
            entry(key, kind="plugin", name=key, value=result.values[out], unit=unit,
                  formula=f"plug-in step {use.use}",
                  inputs=[TraceInput(name=p, value=params[p], unit=unit_of[p], ref=f"param:{p}")
                          for p in use.params],
                  note=f"computed over {sum(len(included[c]) for c in use.collections)} surfaces "
                       f"of {', '.join(use.collections)}; see the layout drawing")

    # Total rules.
    env = {**params, **lists, **plugin_values}
    values: dict[str, Any] = {**params}
    for rule in rs.ordered_rules:
        env[rule.id] = values[rule.id] = _apply(rs, rule, env, rule.id, entry, ref_of, unit_of, None,
                                                list_refs, included)
    values.update(plugin_values)

    for o in rs.outputs:
        for ref in (o.net, o.purchase):
            v = values[ref]
            if isinstance(v, bool) or not isinstance(v, int | float) or v != v or abs(v) == float("inf"):
                raise RunError(f"{rs.id}: output '{o.material}' rule '{ref}' gave {v!r}, not a finite quantity")
    outputs = [OutputQty(material=o.material, label=o.label or o.material, net=float(values[o.net]),
                         purchase=float(values[o.purchase]), unit=o.unit, net_key=o.net,
                         purchase_key=o.purchase) for o in rs.outputs]
    return RunResult(ruleset=rs.id, version=rs.version, title=rs.title, values=values, trace=trace,
                     included={c: [i.id for i in v] for c, v in included.items()}, excluded=excluded,
                     outputs=outputs, plugin_details=details, issues=issues)


def _eval(rs: RuleSet, source: str, env: dict[str, Any], where: str) -> Any:
    try:
        return rs.expr(source).evaluate(env)
    except ExprError as e:
        raise RunError(f"{rs.id} {where}: {e}") from None


def _apply(rs, rule: Rule, env, key, entry, ref_of, unit_of, item: ItemRef | None,
           list_refs: dict[str, list[str]] | None = None, included: dict[str, list[Item]] | None = None):
    names = set(rs.expr(rule.formula).names) | (rs.expr(rule.when).names if rule.when else set())
    inputs: list[TraceInput] = []
    for n in sorted(names):
        if list_refs is not None and n in list_refs:
            coll = n.split(".")[0]
            for it, ref, v in zip(included[coll], list_refs[n], env[n], strict=True):
                inputs.append(TraceInput(name=f"{coll}[{it.label}].{n.split('.')[1]}", value=v, ref=ref))
        else:
            inputs.append(TraceInput(name=n, value=env[n], unit=unit_of.get(n), ref=ref_of(n)))
    note = None
    if rule.when and not _eval(rs, rule.when, env, f"{rule.id}.when"):
        value, note = rule.otherwise, f"condition '{rule.when}' is false, so the value is {rule.otherwise!r}"
    else:
        value = _eval(rs, rule.formula, env, rule.id)
        if rule.when:
            note = f"condition '{rule.when}' is true"
    unit_of[rule.id] = rule.unit
    entry(key, kind="rule", name=rule.id, label=rule.label, formula=rule.formula, value=value,
          unit=rule.unit, inputs=inputs, item=item, note=note)
    return value
