from pathlib import Path

import pytest

from estimator.adapters import AdapterError, load_model
from estimator.estimate import SAMPLES_DIR
from estimator.model import Building
from estimator.sample_ifc import OPENINGS, SPACES, WALLS, build_house


@pytest.fixture(scope="module")
def house_ifc(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("ifc") / "house.ifc"
    build_house().write(str(path))
    return path


def test_generated_ifc_reads_back_to_the_committed_normalized_json(house_ifc):
    b = load_model(house_ifc)
    committed = Building.model_validate_json((SAMPLES_DIR / "house.json").read_text())
    assert b.model_dump(exclude={"source"}) == committed.model_dump(exclude={"source"})


def test_ifc_dimensions_match_the_generator_input(house_ifc):
    b = load_model(house_ifc)  # project units are millimetres; everything must come out in metres
    assert len(b.levels) == 1 and all(w.level_id == b.levels[0].id for w in b.walls)
    walls = {w.name: w for w in b.walls}
    for name, start, end, t in WALLS:
        w = walls[name]
        assert (w.start, w.end, w.thickness, w.height) == (pytest.approx(start), pytest.approx(end), t, 2.7)
    got = sorted((walls_by_id(b)[o.wall_id], o.offset, o.width, o.sill, o.height, o.kind) for o in b.openings)
    want = sorted((wall, off, w, sill, h, cls[3:].lower()) for _, cls, wall, off, w, sill, h in OPENINGS)
    assert got == want
    spaces = {s.name: s for s in b.spaces}
    for name, footprint in SPACES:
        assert sorted(spaces[name].footprint) == sorted(footprint)
    assert [i.message for i in b.issues] == ["1 IfcSlab element(s) are not used by any trade yet"]


def walls_by_id(b):
    return {w.id: w.name for w in b.walls}


def test_wall_without_axis_is_reported_and_skipped(tmp_path):
    f = build_house()
    wall = next(w for w in f.by_type("IfcWall") if w.Name == "Wall E")
    shape = wall.Representation
    shape.Representations = [r for r in shape.Representations if r.RepresentationIdentifier != "Axis"]
    path = tmp_path / "no-axis.ifc"
    f.write(str(path))
    b = load_model(path)
    assert "Wall E" not in {w.name for w in b.walls} and len(b.walls) == len(WALLS) - 1
    assert any(i.severity == "error" and i.element == wall.GlobalId and "Axis" in i.message for i in b.issues)


def test_bent_axis_unhosted_door_and_zero_thickness_wall_are_reported_not_misread(tmp_path):
    import ifcopenshell.api.feature
    import ifcopenshell.api.geometry
    import ifcopenshell.api.root
    import ifcopenshell.util.representation as rep

    f = build_house()
    walls = {w.Name: w for w in f.by_type("IfcWall")}
    # Wall E gets an L-shaped axis: it must be skipped, not read as one straight diagonal wall.
    axis = next(r for r in walls["Wall E"].Representation.Representations if r.RepresentationIdentifier == "Axis")
    axis.Items[0].Points.CoordList = ((0.0, 0.0), (5000.0, 0.0), (5000.0, 3000.0))  # IfcIndexedPolyCurve in mm
    # The front door no longer fills its opening: the hole stays, the door must be reported.
    door = next(d for d in f.by_type("IfcDoor") if d.Name == "Front door")
    ifcopenshell.api.feature.remove_filling(f, element=door)
    # A wall whose thickness rounds to zero must become an issue, not crash the upload.
    body = rep.get_context(f, "Model", "Body", "MODEL_VIEW")
    thin = ifcopenshell.api.root.create_entity(f, ifc_class="IfcWall", name="Foil")
    ifcopenshell.api.geometry.assign_representation(f, product=thin, representation=ifcopenshell.api.geometry.
                                                    add_wall_representation(f, context=body, length=1,
                                                                            height=2, thickness=0.00003))
    ifcopenshell.api.geometry.assign_representation(f, product=thin, representation=ifcopenshell.api.geometry.
                                                    add_axis_representation(f, context=axis.ContextOfItems,
                                                                            axis=[(0.0, 0.0), (1.0, 0.0)]))
    ifcopenshell.api.geometry.edit_object_placement(f, product=thin)
    path = tmp_path / "messy.ifc"
    f.write(str(path))

    b = load_model(path)
    names = {w.name for w in b.walls}
    assert "Wall E" not in names and "Foil" not in names and len(names) == len(WALLS) - 1
    by_element = {i.element: i.message for i in b.issues}
    assert "Axis" in by_element[walls["Wall E"].GlobalId]
    assert "unusable dimensions" in by_element[thin.GlobalId]
    assert "does not fill an opening" in by_element[door.GlobalId]
    assert any(o.kind == "opening" for o in b.openings)  # the empty hole is still deducted


@pytest.mark.parametrize("name, content, message", [
    ("broken.ifc", b"this is not STEP", "not a readable IFC"),
    ("model.json", b'{"name": "x"}', "not a valid building JSON"),
    ("model.dwg", b"AC1032", "unsupported file type"),
])
def test_unreadable_inputs_raise_adapter_errors(tmp_path, name, content, message):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(AdapterError, match=message):
        load_model(path)
