import csv
import io
import json
import math

import ifcopenshell
import pytest
from fastapi.testclient import TestClient

from estimator.engine.units import convert
from estimator.estimate import SAMPLES_DIR
from estimator.web.app import PROJECTS, app
from estimator.web.display import DisplayUnits


@pytest.mark.parametrize("value,unit,system,want,target", [
    (1, "m", "us", 1 / .3048, "ft"),
    (1, "m2", "us", 1 / .3048**2, "ft2"),
    (32, "ft2", "metric", 32 * .3048**2, "m2"),
    (12, "gal", "metric", 12 * 3.785411784, "L"),
    (350, "ft2/gal", "metric", 350 * .3048**2 / 3.785411784, "m2/L"),
    (.37, "ft/ft2", "metric", .37 / .3048, "m/m2"),
    (92, "sheet", "metric", 92, "sheet"),
])
def test_display_converts_dimensions_and_round_trips(value, unit, system, want, target):
    display = DisplayUnits(system)
    assert display.unit(unit) == target
    assert display.value(value, unit) == pytest.approx(want)
    assert convert(display.value(value, unit), target, unit) == pytest.approx(value)
    # A price converts inversely to a quantity; currency totals must never change.
    assert display.value(value, unit) * display.price(38, unit) == pytest.approx(value * 38)


def sample(client):
    result = client.post("/projects/sample", follow_redirects=False)
    assert result.status_code == 303
    return result.headers["location"]


def test_geometry_is_actual_world_space_ifc_with_source_ids_and_trace_links():
    with TestClient(app) as client:
        url = sample(client)
        data = client.get(f"{url}/geometry").json()
        model = ifcopenshell.open(str(SAMPLES_DIR / "house.ifc"))
        assert data["source"] == "IFC" and data["units"] == "m"
        assert data["issues"] == []
        assert len(data["meshes"]) == 22  # 7 walls, 4 rooms, 4 doors, 6 windows, 1 slab
        for mesh in data["meshes"]:
            element = model.by_guid(mesh["id"])
            assert element.is_a() == mesh["type"]
            assert mesh["positions"] and len(mesh["positions"]) % 3 == 0
            assert mesh["indices"] and len(mesh["indices"]) % 3 == 0
            assert all(0 <= i < len(mesh["positions"]) // 3 for i in mesh["indices"])
            assert all(math.isfinite(v) for v in mesh["positions"])
        wall = next(m for m in data["meshes"] if m["name"] == "Wall S")
        # IFC file uses millimetres. Viewer triangles must be in metres, with real window/door cuts.
        assert max(wall["positions"][::3]) == pytest.approx(10)
        assert max(wall["positions"][2::3]) == pytest.approx(2.7)
        assert len(wall["indices"]) > 36  # not a decorative box
        surfaces = {s["id"]: s for s in data["surfaces"]}
        wall_line = data["lines"]["paint:paint_wall_finish"]
        ceiling_line = data["lines"]["paint:paint_ceiling_finish"]
        assert len(wall_line["surface_ids"]) == 16
        assert len(ceiling_line["surface_ids"]) == 4
        assert {surfaces[s]["type"] for s in wall_line["surface_ids"]} == {"wall_faces"}
        assert {surfaces[s]["type"] for s in ceiling_line["surface_ids"]} == {"ceilings"}
        assert len(data["lines"]["drywall:drywall_sheet"]["surface_ids"]) == 20
        assert set(wall_line["source_ids"]) == {src for sid in wall_line["surface_ids"]
                                               for src in surfaces[sid]["source_ids"]}
        assert len(data["trades"]["paint"]) == 20
        client.post(f"{url}/rules", data={"paint.paint_ceilings": "false", "drywall.include_ceilings": "false"})
        changed = client.get(f"{url}/geometry").json()
        assert changed["lines"]["paint:paint_ceiling_finish"]["surface_ids"] == []
        assert len(changed["trades"]["paint"]) == 16
        assert len(changed["lines"]["drywall:drywall_sheet"]["surface_ids"]) == 16
        assert client.get("/p/unknown/geometry").status_code == 404


def test_uploaded_geometry_is_retained_and_json_is_honestly_labelled():
    with TestClient(app) as client:
        for name in ("house.ifc", "house.json"):
            result = client.post("/projects/upload", files={"file": (name, (SAMPLES_DIR / name).read_bytes())},
                                 follow_redirects=False)
            data = client.get(result.headers["location"] + "/geometry").json()
            assert len(data["surfaces"]) == 24  # exterior faces are present but not in either trade
            if name.endswith("ifc"):
                assert len(data["meshes"]) == 22 and data["message"] == ""
            else:
                assert data["meshes"] == [] and "no source IFC mesh" in data["message"]
        empty = {"name": "Empty", "source": "empty.json"}
        result = client.post("/projects/upload", files={"file": ("empty.json", json.dumps(empty))},
                             follow_redirects=False)
        data = client.get(result.headers["location"] + "/geometry").json()
        assert not data["meshes"] and not data["surfaces"]


def test_units_preference_renders_measurements_and_exports_consistently():
    with TestClient(app) as client:
        url = sample(client)
        assert 'ft²' in client.get(url).text
        before = client.get(f"{url}/estimate.csv").text
        result = client.post("/preferences/units", data={"units": "metric", "next": url}, follow_redirects=False)
        assert result.status_code == 303 and result.headers["location"] == url
        assert client.cookies["units"] == "metric"
        assert 'm²' in client.get(url).text
        us = list(csv.DictReader(io.StringIO(before)))
        metric = list(csv.DictReader(io.StringIO(client.get(f"{url}/estimate.csv").text)))
        assert us[0]["unit"] == "gal" and metric[0]["unit"] == "L"
        assert float(metric[0]["purchase quantity"]) == pytest.approx(float(us[0]["purchase quantity"]) * 3.785411784)
        for a, b in zip(us, metric, strict=True):
            assert a["total"] == b["total"]
            assert float(b["purchase quantity"]) * float(b["unit price"]) == pytest.approx(float(b["total"]))
        calculated = float(metric[0]["calculated quantity"])
        allowance = float(metric[0]["allowance (waste, damage, rounding)"])
        assert calculated + allowance == pytest.approx(float(metric[0]["purchase quantity"]), abs=.0001)
        client.post("/preferences/units", data={"units": "us", "next": url})
        assert client.get(f"{url}/estimate.csv").text == before
        assert client.post("/preferences/units", data={"units": "bad"}).status_code == 400
        redirect = client.post("/preferences/units", data={"units": "us", "next": "//example.com"},
                               follow_redirects=False)
        assert redirect.headers["location"] == "/"
        project = PROJECTS[url.rsplit('/', 1)[1]]
        assert project.prices == {} and project.overrides == {}


def test_geometry_errors_and_units_toggle_keep_trace_query():
    with TestClient(app) as client:
        url = sample(client)
        trace_url = f"{url}/trace/paint?key=wall_area"
        assert f'{url}/trace/paint?key=wall_area' in client.get(trace_url).text
        response = client.post("/preferences/units", data={"units": "metric", "next": trace_url})
        assert response.status_code == 200 and "m²" in response.text
        client.post(f"{url}/rules", data={"drywall.screws_per_sheet": "1e308"})
        failed = client.get(f"{url}/geometry")
        assert failed.status_code == 400 and "screw_boxes_purchase" in failed.json()["detail"]
