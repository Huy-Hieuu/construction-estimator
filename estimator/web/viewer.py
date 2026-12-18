"""Source IFC triangulation plus the exact normalized faces consumed by trade rules."""

from pathlib import Path

import ifcopenshell

from estimator.adapters.ifc import _verts
from estimator.engine.runner import RunResult
from estimator.estimate import Estimate
from estimator.model import Issue


def ifc_meshes(path: Path) -> dict:
    model = ifcopenshell.open(str(path))
    issues: list[Issue] = []
    meshes = []
    for element in model.by_type("IfcProduct"):
        if not element.Representation or element.is_a("IfcFeatureElement"):
            continue
        mesh = _verts(element, issues)
        if mesh is None:
            continue
        vertices, triangles = mesh
        if not len(vertices) or not len(triangles):
            continue
        name = (element.LongName if element.is_a("IfcSpace") else None) or element.Name or element.GlobalId
        meshes.append({"id": element.GlobalId, "name": name,
                       "type": element.is_a(), "positions": vertices.ravel().tolist(),
                       "indices": triangles.ravel().tolist()})
    return {"meshes": meshes, "issues": [i.message for i in issues], "units": "m"}


def source_surfaces(run: RunResult, key: str) -> list[str]:
    """Follow the existing trace, including surfaces measured by the layout plug-in."""
    found, visited = set(), set()

    def visit(ref):
        if ref in visited or ref not in run.trace:
            return
        visited.add(ref)
        entry = run.trace[ref]
        if entry.item:
            found.add(entry.item.id)
        if entry.kind == "plugin":
            found.update(s["id"] for s in run.plugin_details[entry.name.split(".")[0]]["surfaces"])
        for item in entry.inputs:
            if item.ref:
                visit(item.ref)

    visit(key)
    return sorted(found)


def geometry_payload(meshes: dict | None, est: Estimate) -> dict:
    building = est.building
    # These are derived takeoff faces, not replacement IFC solids. The browser labels them accordingly.
    surfaces = []
    walls = {w.id: w for w in building.walls}
    spaces = {s.id: s for s in building.spaces}
    for face in est.surfaces.wall_faces:
        wall = walls[face.wall_id]
        dx, dy = wall.end[0] - wall.start[0], wall.end[1] - wall.start[1]
        length = (dx * dx + dy * dy) ** .5
        ux, uy = dx / length, dy / length
        offset = wall.thickness / 2 * (1 if face.side == "left" else -1)
        origin = [wall.start[0] + ux * face.start - uy * offset,
                  wall.start[1] + uy * face.start + ux * offset, face.base_z]
        surfaces.append({"id": face.id, "name": face.label, "type": "wall_faces", "source_ids": face.source_ids,
                         "origin": origin, "direction": [ux, uy], "width": face.length, "height": face.height,
                         "holes": [{"x": o.x, "y": o.y, "width": o.width, "height": o.height}
                                   for o in face.openings]})
    for ceiling in est.surfaces.ceilings:
        space = spaces[ceiling.space_id]
        surfaces.append({"id": ceiling.id, "name": ceiling.label, "type": "ceilings",
                         "source_ids": ceiling.source_ids, "polygon": space.footprint,
                         "z": space.base_z + space.height})
    trades, lines = {}, {}
    for trade, run in est.runs.items():
        trades[trade] = [sid for group in run.included.values() for sid in group]
        for line in est.sheets[trade].lines:
            ids = source_surfaces(run, line.net_key) if line.net else []
            lines[f"{trade}:{line.material}"] = {"name": line.label, "trade": trade, "surface_ids": ids,
                                               "source_ids": sorted({src for s in surfaces if s["id"] in ids
                                                                     for src in s["source_ids"]})}
    return {**(meshes or {"meshes": [], "issues": [], "units": "m"}), "surfaces": surfaces,
            "trades": trades, "lines": lines, "source": "IFC" if meshes is not None else "normalized JSON",
            "message": "" if meshes is not None else "This JSON model has no source IFC mesh. "
                       "Only derived takeoff surfaces are available."}
