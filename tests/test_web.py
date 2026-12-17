import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from estimator.estimate import SAMPLES_DIR
from estimator.web.app import PROJECTS, app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def pid(client):
    r = client.post("/projects/sample", follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[1]


def test_sample_project_pages_render(client, pid):
    home = client.get("/")
    assert home.status_code == 200 and "house.ifc (sample)" in home.text
    model = client.get(f"/p/{pid}")
    assert model.status_code == 200 and "Living room" in model.text and "IfcSlab" in model.text
    est = client.get(f"/p/{pid}/estimate")
    assert est.status_code == 200
    for text in ("Wall paint", "Drywall sheets", "Area method", "Sheet layout", "UNVALIDATED"):
        assert text in est.text
    assert client.get(f"/p/{pid}/rules").status_code == 200
    layout = client.get(f"/p/{pid}/layout")
    assert layout.status_code == 200 and layout.text.count("<svg") == 20
    trace = client.get(f"/p/{pid}/trace/drywall", params={"key": "sheets_purchase"})
    assert trace.status_code == 200 and "layout_purchase if sheet_basis" in trace.text
    board = client.get(f"/p/{pid}/trace/drywall", params={"key": "board_area"}).text
    assert "sum([16 values]) + sum([4 values])" in board  # 16 interior faces, 4 ceilings
    basis = client.get(f"/p/{pid}/trace/drywall", params={"key": "sheets_needed"}).text
    assert "if &#39;layout&#39; == &#39;layout&#39; else" in basis
    assert client.get(f"/p/{pid}/trace/drywall", params={"key": "nope"}).status_code == 404
    assert client.get("/p/unknown/estimate").status_code == 404


def test_csv_export_has_one_row_per_cost_line(client, pid):
    rows = list(csv.DictReader(io.StringIO(client.get(f"/p/{pid}/estimate.csv").text)))
    assert [r["material"] for r in rows] == [line.material for s in PROJECTS[pid].run().sheets.values()
                                             for line in s.lines]
    assert all(r["trace key"] and r["total"] for r in rows)


def test_editing_rules_and_prices_changes_the_estimate(client, pid):
    before = PROJECTS[pid].run()
    form = {"paint.coats": "3", "drywall.sheet_basis": "area", "price.drywall_sheet": "20"}
    r = client.post(f"/p/{pid}/rules", data=form, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/estimate")
    after = PROJECTS[pid].run()
    assert after.runs["paint"].values["wall_paint_gal"] == pytest.approx(
        before.runs["paint"].values["wall_paint_gal"] * 1.5)
    sheets = next(line for line in after.sheets["drywall"].lines if line.material == "drywall_sheet")
    assert sheets.purchase == after.runs["drywall"].values["area_purchase"] and sheets.unit_price == 20
    assert "paint.coats = 3" in client.get(f"/p/{pid}/estimate").text

    client.post(f"/p/{pid}/rules/reset")
    assert PROJECTS[pid].overrides == {} and PROJECTS[pid].prices == {}


@pytest.mark.parametrize("field, value, message", [
    ("paint.coats", "abc", "not a number"),
    ("paint.coats", "9", "outside"),
    ("drywall.sheet_basis", "guess", "not one of"),
    ("price.paint_primer", "-1", "not a price"),
])
def test_invalid_settings_are_rejected_and_nothing_is_saved(client, pid, field, value, message):
    r = client.post(f"/p/{pid}/rules", data={field: value})
    assert r.status_code == 400 and message in r.text
    assert PROJECTS[pid].overrides == {} and PROJECTS[pid].prices == {}


def test_upload_json_and_ifc_and_reject_bad_files(client):
    for name in ("house.json", "house.ifc"):
        r = client.post("/projects/upload", files={"file": (name, (SAMPLES_DIR / name).read_bytes())},
                        follow_redirects=False)
        assert r.status_code == 303, r.text
    bad = client.post("/projects/upload", files={"file": ("notes.txt", b"hello")})
    assert bad.status_code == 400 and "unsupported file type" in bad.text
    broken = client.post("/projects/upload", files={"file": ("x.ifc", b"garbage")})
    assert broken.status_code == 400 and "not a readable IFC" in broken.text
    empty = client.post("/projects/upload", files={"file": ("x.ifc", b"")})
    assert empty.status_code == 400 and "empty" in empty.text
    model = json.loads((SAMPLES_DIR / "house.json").read_text())
    model["spaces"][0]["footprint"] = [[0, 0], [1, 0], [2, 0]]  # a room with no area
    flat = client.post("/projects/upload", files={"file": ("flat.json", json.dumps(model))})
    assert flat.status_code == 400 and "encloses no area" in flat.text


def test_odd_file_names_and_failing_runs_do_not_crash(client):
    r = client.post("/projects/upload", follow_redirects=False,
                    files={"file": ('nhà "mẫu".json', (SAMPLES_DIR / "house.json").read_bytes())})
    pid = r.headers["location"].rsplit("/", 1)[1]
    download = client.get(f"/p/{pid}/model.json")
    assert download.status_code == 200 and download.json()["name"] == "Sample house"
    client.post(f"/p/{pid}/rules", data={"drywall.screws_per_sheet": "1e308"})
    for page in ("estimate", "estimate.csv"):
        failed = client.get(f"/p/{pid}/{page}")
        assert failed.status_code == 400 and "could not run" in failed.text
