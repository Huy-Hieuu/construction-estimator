"""Sample IFC -> normalized model -> surfaces -> rules -> priced cost sheets, checked against
quantities computed independently from the generator's own room and opening tables."""

import math

import pytest

from estimator.adapters import load_model
from estimator.estimate import SAMPLES_DIR, estimate, load_default_pricebook, load_rulesets
from estimator.sample_ifc import HEIGHT, OPENINGS, SPACES
from estimator.surfaces import polygon_area


def perimeter(pts):
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:] + pts[:1], strict=True))


@pytest.fixture(scope="module")
def est():
    return estimate(load_model(SAMPLES_DIR / "house.ifc"), load_rulesets(), load_default_pricebook())


def test_sample_house_quantities(est):
    # Every room wall is HEIGHT tall; an opening in a partition is seen from two rooms, in an outer wall from one.
    gross = sum(perimeter(fp) for _, fp in SPACES) * HEIGHT
    openings = sum(w * h * (2 if wall.startswith("Partition") else 1) for _, _, wall, _, w, _, h in OPENINGS)
    ceilings = sum(polygon_area(fp) for _, fp in SPACES)
    paint = est.runs["paint"].values
    assert paint["wall_area"] == pytest.approx(gross - openings)
    assert paint["ceiling_area"] == pytest.approx(ceilings)
    drywall = est.runs["drywall"].values
    assert drywall["board_area"] == pytest.approx(gross - openings + ceilings)
    assert drywall["layout.covered_area"] == pytest.approx(drywall["board_area"])
    # 16 interior faces + 4 ceilings were laid out; 4 exterior faces were excluded by the rule set's `where`.
    assert len(est.runs["drywall"].plugin_details["layout"]["surfaces"]) == 20
    assert len(est.runs["drywall"].excluded["wall_faces"]) == 4


def test_sample_house_cost_sheet_is_complete_and_traceable(est):
    assert set(est.sheets) == {"paint", "drywall"}
    for trade, sheet in est.sheets.items():
        run = est.runs[trade]
        assert sheet.lines and all(line.total is not None and line.problem is None for line in sheet.lines)
        for line in sheet.lines:
            assert line.purchase >= line.net >= 0
            assert line.purchase == int(line.purchase)  # bought in whole units
            assert line.purchase_key in run.trace and line.net_key in run.trace
    assert est.total == pytest.approx(sum(s.total for s in est.sheets.values())) and est.total > 0

    # Walk the trace of the drywall purchase down to model elements: every path must end at
    # a parameter, a plug-in, or a measured input that names its IFC source element.
    run = est.runs["drywall"]
    seen, stack, sources = set(), [est.sheets["drywall"].lines[0].purchase_key], set()
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        entry = run.trace[key]
        if entry.kind == "input":
            assert entry.item.source_ids
            sources.update(entry.item.source_ids)
        stack += [i.ref for i in entry.inputs if i.ref]
    ifc_ids = {w.source_id for w in est.building.walls} | {s.source_id for s in est.building.spaces}
    assert sources and sources <= ifc_ids
