import math

import pytest

from estimator.engine.expr import Expr, ExprError
from estimator.engine.ruleset import Plugin, RuleSetError, parse_ruleset, register_plugin
from estimator.engine.runner import Item, PluginResult, RunError, run
from estimator.engine.units import UnitError, convert


def ruleset(**over):
    base = {"id": "t", "version": "1.2.3", "title": "test", "parameters": {"k": {"value": 2}}, "rules": []}
    return parse_ruleset(base | over)


def rule(id, formula, **kw):
    return {"id": id, "formula": formula, **kw}


# --- expressions -----------------------------------------------------------------------------

def test_expr_arithmetic_functions_and_conditionals():
    env = {"a": 3.0, "b": 4.0, "name": "layout", "xs.v": [1, 2, 3]}
    assert Expr("sqrt(a ** 2 + b ** 2)").evaluate(env) == 5
    assert Expr("ceil(a / 2) + floor(b / 3) - abs(-1)").evaluate(env) == 2
    assert Expr("a if name == 'layout' else b").evaluate(env) == 3
    assert Expr("sum(xs.v) + count(xs.v) + max(xs.v)").evaluate(env) == 12
    assert Expr("not (a > b) and 1 < a <= 3").evaluate(env) is True
    assert Expr("a and 0 or b").evaluate(env) == 4
    assert Expr("convert(1, 'gal', 'L')").evaluate(env) == pytest.approx(3.785411784)
    assert Expr("sum(xs.v)").names == {"xs.v"}


@pytest.mark.parametrize("src", [
    "__import__('os').system('x')", "a.__class__", "(lambda: 1)()", "[1, 2]", "a[0]", "open('f')",
    "round(a, ndigits=1)", "x.y.z", "f'{a}'", "a := 1",
])
def test_expr_rejects_anything_outside_the_whitelist(src):
    with pytest.raises(ExprError):
        Expr(src)


def test_expr_runtime_errors_are_reported_with_the_formula():
    with pytest.raises(ExprError, match="a / b"):
        Expr("a / b").evaluate({"a": 1, "b": 0})
    with pytest.raises(ExprError, match="too large"):
        Expr("2 ** 1000").evaluate({})
    for src in ("(((9 ** 64) ** 64) ** 64)", "(0 - 8) ** 0.5", "'ab' * 100000000", "ceil(1e308 * 10)"):
        with pytest.raises(ExprError):
            Expr(src).evaluate({})


def test_output_that_is_not_a_finite_number_is_a_run_error():
    rs = ruleset(parameters={"k": {"value": "x", "choices": ["x"]}}, rules=[rule("q", "k")],
                 outputs=[{"material": "m", "net": "q", "purchase": "q", "unit": "each"}])
    with pytest.raises(RunError, match="not a finite quantity"):
        run(rs, {})


# --- units -----------------------------------------------------------------------------------

def test_unit_conversion_and_dimension_check():
    assert convert(350, "ft2/gal", "m2/L") == pytest.approx(350 * 0.3048**2 / 3.785411784)
    assert convert(10, "%", "1") == pytest.approx(0.1)
    assert convert(1, "m3", "L") == pytest.approx(1000)
    assert convert(12, "in", "m") == pytest.approx(0.3048)
    with pytest.raises(UnitError):
        convert(1, "m2", "L")
    with pytest.raises(UnitError):
        convert(1, "sheet", "box")
    with pytest.raises(UnitError):
        convert(1, "furlong", "m")


# --- rule set validation ---------------------------------------------------------------------

def test_rules_run_in_dependency_order_not_file_order():
    rs = ruleset(rules=[rule("c", "b * 10"), rule("b", "a + 1"), rule("a", "k * 2")])
    assert [r.id for r in rs.ordered_rules] == ["a", "b", "c"]
    assert run(rs, {}).values["c"] == 50


def test_cycles_are_rejected_with_their_path():
    with pytest.raises(RuleSetError, match="cycle a -> b -> c -> a"):
        ruleset(rules=[rule("a", "b"), rule("b", "c"), rule("c", "a + k")])
    with pytest.raises(RuleSetError, match="cycle a -> a"):
        ruleset(rules=[rule("a", "a + 1")])


@pytest.mark.parametrize("bad, message", [
    ({"rules": [rule("a", "nope + 1")]}, "undefined name"),
    ({"rules": [rule("a", "1"), rule("a", "2")]}, "defined twice"),
    ({"rules": [rule("k", "1")]}, "shadows"),
    ({"rules": [rule("Bad-Id", "1")]}, "lower_snake_case"),
    ({"rules": [rule("a", "1", unit="parsec")]}, "unknown unit"),
    ({"parameters": {"k": {"value": 1, "unit": "m", "to": "L"}}}, "different dimensions"),
    ({"parameters": {"k": {"value": "x", "choices": ["a", "b"]}}}, "not one of"),
    ({"outputs": [{"material": "m", "net": "zz", "purchase": "zz", "unit": "each"}]}, "unknown rule"),
    ({"plugins": {"p": {"use": "no.such.step", "collections": []}}}, "unknown step"),
    ({"surprise": 1}, "Extra inputs"),
])
def test_invalid_rule_sets_are_rejected_at_load(bad, message):
    with pytest.raises(RuleSetError, match=message):
        ruleset(**bad)


def test_item_rules_cannot_read_totals_and_totals_read_item_lists():
    with pytest.raises(RuleSetError, match="undefined name"):
        ruleset(inputs={"rooms": ["area"]}, items={"rooms": {"rules": [rule("x", "total")]}},
                rules=[rule("total", "1")])
    rs = ruleset(inputs={"rooms": ["area"]}, items={"rooms": {"rules": [rule("x", "area * k")]}},
                 rules=[rule("total", "sum(rooms.x)")])
    items = [Item(id=str(i), label=f"r{i}", source_ids=[f"s{i}"], fields={"area": a}) for i, a in enumerate([1, 2])]
    assert run(rs, {"rooms": items}).values["total"] == 6


# --- running and tracing ---------------------------------------------------------------------

def test_conditions_where_filters_and_when_otherwise():
    rs = ruleset(
        parameters={"k": {"value": 2}, "on": {"value": False}},
        inputs={"faces": ["area", "exterior"]},
        items={"faces": {"where": "not exterior", "rules": [rule("net", "area")]}},
        rules=[rule("total", "sum(faces.net)"), {**rule("extra", "total * k"), "when": "on", "else": -1}],
    )
    items = [Item(id="in", label="in", source_ids=[], fields={"area": 5, "exterior": False}),
             Item(id="out", label="out", source_ids=[], fields={"area": 7, "exterior": True})]
    r = run(rs, {"faces": items})
    assert r.values["total"] == 5
    assert r.excluded == {"faces": ["out"]} and r.included == {"faces": ["in"]}
    assert r.values["extra"] == -1
    assert "false" in r.trace["extra"].note
    assert run(rs, {"faces": items}, {"on": "true"}).values["extra"] == 10


def test_trace_records_rule_version_formula_inputs_and_sources():
    rs = ruleset(
        parameters={"cov": {"value": 350, "unit": "ft2/gal", "to": "m2/L"}},
        inputs={"faces": ["area"]},
        items={"faces": {"rules": [rule("net", "area * 2", unit="m2")]}},
        rules=[rule("litres", "sum(faces.net) / cov", unit="L")],
    )
    r = run(rs, {"faces": [Item(id="f1", label="Face 1", source_ids=["GUID-1"], fields={"area": 4.0})]})
    t = r.trace["litres"]
    assert (t.ruleset, t.version, t.formula, t.unit) == ("t", "1.2.3", "sum(faces.net) / cov", "L")
    assert {i.ref for i in t.inputs} == {"param:cov", "faces[f1].net"}
    item_rule = r.trace["faces[f1].net"]
    assert item_rule.item.source_ids == ["GUID-1"]
    assert [i.ref for i in item_rule.inputs] == ["faces[f1].area"]
    assert r.trace["faces[f1].area"].kind == "input"
    param = r.trace["param:cov"]
    assert param.value == pytest.approx(convert(350, "ft2/gal", "m2/L"))
    assert param.inputs[0].value == 350 and param.inputs[0].unit == "ft2/gal"
    assert r.values["litres"] == pytest.approx(8 / param.value)


def test_overrides_are_validated():
    rs = ruleset(parameters={"k": {"value": 2, "min": 1, "max": 5}})
    assert run(rs, {}, {"k": "4"}).values["k"] == 4
    for bad in ("9", "abc", "nan"):
        with pytest.raises(RuleSetError):
            run(rs, {}, {"k": bad})
    with pytest.raises(RuleSetError, match="unknown parameter"):
        run(rs, {}, {"nope": 1})


def test_missing_item_input_is_an_error_not_a_guess():
    rs = ruleset(inputs={"faces": ["area", "height"]})
    with pytest.raises(RunError, match="lacks input"):
        run(rs, {"faces": [Item(id="f", label="f", source_ids=[], fields={"area": 1})]})


def test_plugins_feed_total_rules_and_are_traced():
    seen = {}

    def step(items, params):
        seen.update(items=[i.id for i in items["faces"]], params=params)
        return PluginResult(values={"count": float(len(items["faces"]) * params["k"])})

    register_plugin(Plugin(name="test.count", outputs={"count": "each"}, fn=step))
    rs = ruleset(inputs={"faces": ["exterior"]}, items={"faces": {"where": "not exterior"}},
                 plugins={"p": {"use": "test.count", "collections": ["faces"], "params": ["k"]}},
                 rules=[rule("double", "p.count * 2")])
    items = [Item(id=i, label=i, source_ids=[], fields={"exterior": i == "x"}) for i in ("a", "b", "x")]
    r = run(rs, {"faces": items})
    assert seen == {"items": ["a", "b"], "params": {"k": 2}}
    assert r.values["double"] == 8
    assert r.trace["p.count"].kind == "plugin" and r.trace["double"].inputs[0].ref == "p.count"


def test_shipped_rule_sets_load():
    from estimator.estimate import load_default_pricebook, load_rulesets

    rulesets = load_rulesets()
    book = load_default_pricebook()
    for rs in rulesets.values():
        assert rs.status == "UNVALIDATED"
        for out in rs.outputs:
            assert out.material in book.items, out.material
            assert math.isclose(convert(1, out.unit, book.items[out.material].unit), 1)
