"""IFC reader built on IfcOpenShell (geometry kernel: Open CASCADE).

Dimensions come from the evaluated geometry in world coordinates, not from
optional property sets, so they are consistent with what a viewer shows:
- walls: the Axis representation gives the direction; the body mesh gives
  length, thickness, base and height along / across that direction;
- openings: the IfcOpeningElement body projected onto the host wall;
- spaces: the outline of the bottom faces of the space body.
Anything that cannot be read is reported as an Issue and left out.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape
import ifcopenshell.util.unit
import numpy as np
from pydantic import ValidationError

from estimator.adapters import AdapterError
from estimator.geometry import drop_collinear
from estimator.model import Building, Issue, Level, Opening, Space, Wall

_SETTINGS = ifcopenshell.geom.settings()
_SETTINGS.set("use-world-coords", True)
_USED = {"IfcWall", "IfcDoor", "IfcWindow"}


def read(path: Path) -> Building:
    try:
        f = ifcopenshell.open(str(path))
    except Exception as e:  # IfcOpenShell raises several unrelated types for unreadable files
        raise AdapterError(f"{path.name} is not a readable IFC file: {e}") from None
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    issues: list[Issue] = []
    levels = [Level(id=s.GlobalId, name=s.Name or s.GlobalId, elevation=float(s.Elevation or 0) * scale)
              for s in f.by_type("IfcBuildingStorey")]
    walls, openings = [], []
    for w in f.by_type("IfcWall"):
        wall = _checked(w, issues, _wall, w, scale, issues)
        if wall:
            walls.append(wall)
            openings += _openings(w, wall, issues)
    spaces = [s for s in (_checked(e, issues, _space, e, issues) for e in f.by_type("IfcSpace")) if s]
    hosted = {o.source_id for o in openings}
    for e in [*f.by_type("IfcDoor"), *f.by_type("IfcWindow")]:
        if e.GlobalId not in hosted:
            issues.append(Issue(severity="warning", element=e.GlobalId,
                                message=f"{e.is_a()} '{e.Name}' does not fill an opening in a readable wall; "
                                        "it is not deducted from any surface"))

    ignored = Counter(e.is_a() for e in f.by_type("IfcElement")
                      if not any(e.is_a(t) for t in _USED) and not e.is_a("IfcFeatureElement"))
    for cls, n in sorted(ignored.items()):
        issues.append(Issue(severity="warning", message=f"{n} {cls} element(s) are not used by any trade yet"))
    if not spaces:
        issues.append(Issue(severity="error", message="no IfcSpace found: rooms are needed to know which "
                                                       "wall faces are interior"))
    projects = f.by_type("IfcProject")
    name = (projects[0].Name if projects else None) or path.stem
    try:
        return Building(name=name, source=f"ifc:{path.name}", levels=levels, spaces=spaces, walls=walls,
                        openings=openings, issues=issues)
    except ValidationError as e:  # e.g. duplicate GlobalIds in a corrupt file
        raise AdapterError(f"{path.name}: inconsistent model: {e.errors()[0]['msg']}") from None


def _checked(element, issues: list[Issue], build, *args):
    """Build one normalized element; values the model rejects (e.g. zero thickness) become an issue."""
    try:
        return build(*args)
    except ValidationError as e:
        issues.append(Issue(severity="error", element=element.GlobalId,
                            message=f"{element.is_a()} '{element.Name}': unusable dimensions "
                                    f"({e.errors()[0]['msg']}); skipped"))
        return None


def _verts(element, issues: list[Issue]) -> tuple[np.ndarray, np.ndarray] | None:
    try:
        shape = ifcopenshell.geom.create_shape(_SETTINGS, element)
    except Exception as e:  # geometry kernel errors are plain RuntimeErrors with varying text
        issues.append(Issue(severity="error", element=element.GlobalId,
                            message=f"{element.is_a()} '{element.Name}': geometry failed ({e}); skipped"))
        return None
    g = shape.geometry
    return ifcopenshell.util.shape.get_vertices(g), ifcopenshell.util.shape.get_faces(g)


def _level_id(element) -> str | None:
    container = ifcopenshell.util.element.get_container(element) or ifcopenshell.util.element.get_aggregate(
        element)
    return container.GlobalId if container and container.is_a("IfcBuildingStorey") else None


def _axis(w, scale: float) -> tuple[np.ndarray, np.ndarray] | None:
    rep = ifcopenshell.util.representation.get_representation(w, "Model", "Axis", "GRAPH_VIEW")
    if not rep or not rep.Items:
        return None
    curve = rep.Items[0]
    if curve.is_a("IfcPolyline"):
        pts = [p.Coordinates for p in curve.Points]
    elif curve.is_a("IfcIndexedPolyCurve") and not any(s.is_a("IfcArcIndex") for s in curve.Segments or []):
        pts = list(curve.Points.CoordList)
    else:
        return None
    pts = np.array([p[:2] for p in pts], float)
    d = pts[-1] - pts[0]
    if np.linalg.norm(d) == 0:
        return None
    # Straight only: every axis point must lie on the line from the first to the last (bent walls are skipped).
    off = np.abs((pts[:, 0] - pts[0, 0]) * d[1] - (pts[:, 1] - pts[0, 1]) * d[0]) / np.linalg.norm(d)
    if off.max() * scale > 0.001:
        return None
    m = ifcopenshell.util.placement.get_local_placement(w.ObjectPlacement)
    a, b = ((m @ np.array([p[0], p[1], 0.0, 1.0]))[:2] * scale for p in (pts[0], pts[-1]))
    return a, (b - a) / np.linalg.norm(b - a)


def _wall(w, scale: float, issues: list[Issue]) -> Wall | None:
    axis = _axis(w, scale)
    if axis is None:
        issues.append(Issue(severity="error", element=w.GlobalId,
                            message=f"wall '{w.Name}': no straight Axis representation; skipped "
                                    "(curved walls and axis-less walls are not supported yet)"))
        return None
    mesh = _verts(w, issues)
    if mesh is None:
        return None
    v = mesh[0]
    p, u = axis
    n = np.array([-u[1], u[0]])
    s, t = (v[:, :2] - p) @ u, (v[:, :2] - p) @ n
    c = (t.min() + t.max()) / 2
    start, end = p + s.min() * u + c * n, p + s.max() * u + c * n
    return Wall(id=w.GlobalId, source_id=w.GlobalId, name=w.Name or w.GlobalId, level_id=_level_id(w),
                start=(round(start[0], 4), round(start[1], 4)), end=(round(end[0], 4), round(end[1], 4)),
                thickness=round(t.max() - t.min(), 4), base_z=round(v[:, 2].min(), 4),
                height=round(v[:, 2].max() - v[:, 2].min(), 4))


def _openings(w, wall: Wall, issues: list[Issue]) -> list[Opening]:
    out = []
    a, b = np.array(wall.start), np.array(wall.end)
    length = np.linalg.norm(b - a)
    u = (b - a) / length
    for rel in w.HasOpenings:
        op = rel.RelatedOpeningElement
        mesh = _verts(op, issues)
        if mesh is None:
            continue
        v = mesh[0]
        s = (v[:, :2] - a) @ u
        lo, hi = max(s.min(), 0.0), min(s.max(), length)
        z0 = max(v[:, 2].min(), wall.base_z)
        z1 = min(v[:, 2].max(), wall.base_z + wall.height)
        if hi - lo <= 0 or z1 - z0 <= 0:
            issues.append(Issue(severity="warning", element=op.GlobalId,
                                message=f"opening '{op.Name}' does not intersect wall '{wall.name}'; ignored"))
            continue
        opening = _checked(op, issues, _opening, op, wall, lo, hi, z0, z1)
        if opening:
            out.append(opening)
    return out


def _opening(op, wall: Wall, lo: float, hi: float, z0: float, z1: float) -> Opening:
    fillings = [r.RelatedBuildingElement for r in op.HasFillings]
    filler = fillings[0] if fillings else None
    kind = "door" if filler and filler.is_a("IfcDoor") else "window" if filler and filler.is_a(
        "IfcWindow") else "opening"
    src = filler or op
    return Opening(id=src.GlobalId, source_id=src.GlobalId, kind=kind, wall_id=wall.id,
                   offset=round(lo, 4), width=round(hi - lo, 4),
                   sill=round(z0 - wall.base_z, 4), height=round(z1 - z0, 4))


def _space(e, issues: list[Issue]) -> Space | None:
    mesh = _verts(e, issues)
    if mesh is None:
        return None
    v, faces = mesh
    footprint = _bottom_outline(v, faces)
    if footprint is None:
        issues.append(Issue(severity="error", element=e.GlobalId,
                            message=f"space '{e.Name}': could not read a single floor outline; skipped"))
        return None
    zmin, zmax = v[:, 2].min(), v[:, 2].max()
    return Space(id=e.GlobalId, source_id=e.GlobalId, name=e.LongName or e.Name or e.GlobalId,
                 level_id=_level_id(e), footprint=footprint, base_z=round(zmin, 4),
                 height=round(zmax - zmin, 4))


def _bottom_outline(v: np.ndarray, faces: np.ndarray) -> list[tuple[float, float]] | None:
    """Boundary loop of the triangles lying on the lowest plane (shared edges cancel out)."""
    zmin = v[:, 2].min()
    key = [tuple(np.round(p[:2], 5)) for p in v]
    directed = set()
    for tri in faces:
        if all(abs(v[i, 2] - zmin) < 1e-6 for i in tri):
            for i, j in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                directed.add((key[i], key[j]))
    nxt = {a: b for a, b in directed if (b, a) not in directed}
    if not nxt:
        return None
    start = min(nxt)
    loop, p = [start], nxt[start]
    while p != start:
        if p not in nxt or len(loop) > len(nxt):
            return None
        loop.append(p)
        p = nxt[p]
    if len(loop) != len(nxt):
        return None  # several loops (a room with a hole, or two rooms in one IfcSpace)
    return [(float(x), float(y)) for x, y in drop_collinear(loop)]
