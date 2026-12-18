"""Generate the synthetic sample house as a real IFC4 file with the IfcOpenShell API.

One storey, 10 m x 8 m, four rooms, exterior walls 200 mm, partitions 100 mm,
doors and windows hosted in walls through IfcOpeningElement, plus a floor slab
that no current trade uses (it shows up as an extraction note). Project length
unit is millimetre on purpose, so the extractor's unit scaling is exercised.

    uv run python -m estimator.sample_ifc samples/house.ifc
"""

from __future__ import annotations

import sys
import uuid

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import ifcopenshell.guid
import numpy as np

HEIGHT = 2.7
EXT, INT = 0.2, 0.1
# name, start, end, thickness
WALLS = [
    ("Wall S", (0, 0), (10, 0), EXT),
    ("Wall E", (10, 0), (10, 8), EXT),
    ("Wall N", (10, 8), (0, 8), EXT),
    ("Wall W", (0, 8), (0, 0), EXT),
    ("Partition Y5", (0, 5), (10, 5), INT),
    ("Partition X6", (6, 0), (6, 5), INT),
    ("Partition X4", (4, 5), (4, 8), INT),
]
# name, class, wall, offset along wall, width, sill, height
OPENINGS = [
    ("Front door", "IfcDoor", "Wall S", 2.0, 0.9, 0.0, 2.1),
    ("Living window", "IfcWindow", "Wall S", 3.6, 1.8, 0.9, 1.2),
    ("Kitchen window S", "IfcWindow", "Wall S", 7.4, 1.2, 1.0, 1.1),
    ("Kitchen window E", "IfcWindow", "Wall E", 2.0, 1.2, 1.0, 1.1),
    ("Bedroom 2 window", "IfcWindow", "Wall N", 2.2, 1.4, 0.9, 1.2),
    ("Bedroom 1 window", "IfcWindow", "Wall N", 7.5, 1.2, 0.9, 1.2),
    ("Living window W", "IfcWindow", "Wall W", 5.0, 1.2, 0.9, 1.2),
    ("Kitchen door", "IfcDoor", "Partition X6", 3.0, 0.8, 0.0, 2.1),
    ("Bedroom 1 door", "IfcDoor", "Partition Y5", 2.0, 0.8, 0.0, 2.1),
    ("Bedroom 2 door", "IfcDoor", "Partition Y5", 7.0, 0.8, 0.0, 2.1),
]
# name, footprint (inner faces of the walls)
SPACES = [
    ("Living room", [(0.1, 0.1), (5.95, 0.1), (5.95, 4.95), (0.1, 4.95)]),
    ("Kitchen", [(6.05, 0.1), (9.9, 0.1), (9.9, 4.95), (6.05, 4.95)]),
    ("Bedroom 1", [(0.1, 5.05), (3.95, 5.05), (3.95, 7.9), (0.1, 7.9)]),
    ("Bedroom 2", [(4.05, 5.05), (9.9, 5.05), (9.9, 7.9), (4.05, 7.9)]),
]


def _matrix(origin, direction, z) -> np.ndarray:
    ux, uy = direction
    return np.array([[ux, -uy, 0, origin[0]], [uy, ux, 0, origin[1]], [0, 0, 1, z], [0, 0, 0, 1]], float)


def build_house() -> ifcopenshell.file:
    f = ifcopenshell.file(schema="IFC4")
    project = ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="Sample house")
    ifcopenshell.api.unit.assign_unit(f)  # millimetres
    model = ifcopenshell.api.context.add_context(f, context_type="Model")
    body = ifcopenshell.api.context.add_context(f, context_type="Model", context_identifier="Body",
                                                target_view="MODEL_VIEW", parent=model)
    axis = ifcopenshell.api.context.add_context(f, context_type="Model", context_identifier="Axis",
                                                target_view="GRAPH_VIEW", parent=model)
    site = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuilding", name="House")
    storey = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuildingStorey", name="Ground floor")
    storey.Elevation = 0.0
    ifcopenshell.api.aggregate.assign_object(f, products=[site], relating_object=project)
    ifcopenshell.api.aggregate.assign_object(f, products=[building], relating_object=site)
    ifcopenshell.api.aggregate.assign_object(f, products=[storey], relating_object=building)

    walls = {}
    for name, p1, p2, t in WALLS:
        p1, p2 = np.array(p1, float), np.array(p2, float)
        length = float(np.linalg.norm(p2 - p1))
        u = (p2 - p1) / length
        wall = ifcopenshell.api.root.create_entity(f, ifc_class="IfcWall", name=name)
        rep = ifcopenshell.api.geometry.add_wall_representation(
            f, context=body, length=length, height=HEIGHT, thickness=t, offset=-t / 2)
        ifcopenshell.api.geometry.assign_representation(f, product=wall, representation=rep)
        rep = ifcopenshell.api.geometry.add_axis_representation(f, context=axis, axis=[(0.0, 0.0), (length, 0.0)])
        ifcopenshell.api.geometry.assign_representation(f, product=wall, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(f, product=wall, matrix=_matrix(p1, u, 0.0))
        ifcopenshell.api.spatial.assign_container(f, products=[wall], relating_structure=storey)
        walls[name] = (wall, p1, u, t)

    for name, cls, wall_name, offset, width, sill, height in OPENINGS:
        wall, p1, u, t = walls[wall_name]
        matrix = _matrix(p1 + u * offset, u, sill)
        opening = ifcopenshell.api.root.create_entity(f, ifc_class="IfcOpeningElement", name=f"{name} opening")
        rep = ifcopenshell.api.geometry.add_wall_representation(
            f, context=body, length=width, height=height, thickness=t + 0.1, offset=-(t + 0.1) / 2)
        ifcopenshell.api.geometry.assign_representation(f, product=opening, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(f, product=opening, matrix=matrix)
        ifcopenshell.api.feature.add_feature(f, feature=opening, element=wall)
        filling = ifcopenshell.api.root.create_entity(f, ifc_class=cls, name=name)
        filling.OverallWidth, filling.OverallHeight = width * 1000, height * 1000
        # Give the source IFC real door/window bodies so they can be inspected in the viewer.
        make_rep = (ifcopenshell.api.geometry.add_door_representation if cls == "IfcDoor"
                    else ifcopenshell.api.geometry.add_window_representation)
        rep = make_rep(f, context=body, overall_height=height, overall_width=width,
                       lining_properties={"LiningDepth": t, "LiningOffset": -t / 2})
        ifcopenshell.api.geometry.assign_representation(f, product=filling, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(f, product=filling, matrix=matrix)
        ifcopenshell.api.feature.add_filling(f, opening=opening, element=filling)
        ifcopenshell.api.spatial.assign_container(f, products=[filling], relating_structure=storey)

    for name, footprint in SPACES:
        space = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSpace", name=name)
        rep = ifcopenshell.api.geometry.add_slab_representation(f, context=body, depth=HEIGHT, polyline=footprint)
        ifcopenshell.api.geometry.assign_representation(f, product=space, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(f, product=space, matrix=np.eye(4))
        ifcopenshell.api.aggregate.assign_object(f, products=[space], relating_object=storey)

    slab = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSlab", name="Ground slab")
    rep = ifcopenshell.api.geometry.add_slab_representation(
        f, context=body, depth=0.2, polyline=[(-0.1, -0.1), (10.1, -0.1), (10.1, 8.1), (-0.1, 8.1)])
    ifcopenshell.api.geometry.assign_representation(f, product=slab, representation=rep)
    ifcopenshell.api.geometry.edit_object_placement(f, product=slab, matrix=_matrix((0, 0), (1, 0), -0.2))
    ifcopenshell.api.spatial.assign_container(f, products=[slab], relating_structure=storey)

    # Stable GlobalIds, so the sample and everything traced to it do not change between runs.
    for i, entity in enumerate(f.by_type("IfcRoot")):
        entity.GlobalId = ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, f"sample-house/{i}").hex)
    return f


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m estimator.sample_ifc OUT.ifc")
    build_house().write(sys.argv[1])
