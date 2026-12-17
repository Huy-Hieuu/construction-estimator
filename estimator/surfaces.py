"""Derive finishable surfaces (wall faces per room, ceilings) from the normalized model.

A wall has two faces. Each face is split by the rooms it bounds: a face segment
exists where a space footprint edge lies on the face plane. This is how
"which room does this side of the wall belong to" is answered from geometry
alone, without trusting room/wall relationship metadata that real models often lack.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel

from estimator.model import Building, Issue, Point2, Space, Wall

TOL = 0.02  # metres; how far a room edge may sit from a wall face and still bound it


class OpeningCut(BaseModel):
    """An opening as seen on one face; x along the wall direction, y up from the face base."""

    opening_id: str
    source_id: str
    kind: str
    x: float
    y: float
    width: float
    height: float


class WallFace(BaseModel):
    id: str
    label: str
    wall_id: str
    side: Literal["left", "right"]  # left/right of the wall direction start -> end
    space_id: str | None  # None: no room on this side (exterior)
    exterior: bool
    start: float  # along the wall centreline from wall.start
    end: float
    base_z: float
    height: float
    openings: list[OpeningCut]
    source_ids: list[str]

    @property
    def length(self) -> float:
        return self.end - self.start

    @property
    def gross_area(self) -> float:
        return self.length * self.height

    @property
    def opening_area(self) -> float:
        return sum(o.width * o.height for o in self.openings)


class Ceiling(BaseModel):
    id: str
    label: str
    space_id: str
    area: float
    width: float  # short side of the (bounding) rectangle
    length: float  # long side
    rectangular: bool
    source_ids: list[str]


class Surfaces(BaseModel):
    wall_faces: list[WallFace]
    ceilings: list[Ceiling]
    issues: list[Issue]


def derive_surfaces(b: Building) -> Surfaces:
    issues: list[Issue] = []
    faces: list[WallFace] = []
    max_thickness = max((w.thickness for w in b.walls), default=0.0)
    for wall in b.walls:
        faces += _wall_faces(b, wall, max_thickness, issues)
    for space in b.spaces:
        if not any(f.space_id == space.id for f in faces):
            issues.append(Issue(severity="warning", element=space.source_id,
                                message=f"space '{space.name}': no wall face lies on its boundary; "
                                        "its walls are missing or do not touch the room outline"))
    ceilings = [_ceiling(s) for s in b.spaces]
    return Surfaces(wall_faces=faces, ceilings=ceilings, issues=issues)


def _wall_faces(b: Building, wall: Wall, gap_ok: float, issues: list[Issue]) -> list[WallFace]:
    (px, py), (ex, ey) = wall.start, wall.end
    length = math.hypot(ex - px, ey - py)
    u = ((ex - px) / length, (ey - py) / length)
    n = (-u[1], u[0])
    spaces = {s.id: s for s in b.spaces}
    out: list[WallFace] = []
    for side, offset in (("left", wall.thickness / 2), ("right", -wall.thickness / 2)):
        found: dict[str, list[tuple[float, float]]] = {}
        for space in b.spaces:
            for a, c in _edges(space.footprint):
                da = (a[0] - px) * n[0] + (a[1] - py) * n[1]
                dc = (c[0] - px) * n[0] + (c[1] - py) * n[1]
                if abs(da - offset) > TOL or abs(dc - offset) > TOL:
                    continue
                sa = (a[0] - px) * u[0] + (a[1] - py) * u[1]
                sc = (c[0] - px) * u[0] + (c[1] - py) * u[1]
                lo, hi = max(min(sa, sc), 0.0), min(max(sa, sc), length)
                if hi - lo > TOL:
                    found.setdefault(space.id, []).append((lo, hi))
        if not found:
            out.append(_face(wall, side, None, None, 0.0, length, wall.base_z, wall.height, b, ""))
            continue
        covered: list[tuple[float, float]] = []
        for space_id, intervals in found.items():
            space = spaces[space_id]
            base = max(wall.base_z, space.base_z)
            top = min(wall.base_z + wall.height, space.base_z + space.height)
            if top - base <= TOL:
                continue
            merged = _merge(intervals)
            covered += merged
            for i, (lo, hi) in enumerate(merged):
                suffix = f"#{i + 1}" if len(merged) > 1 else ""
                out.append(_face(wall, side, space, space_id, lo, hi, base, top - base, b, suffix))
        for lo, hi in _gaps(_merge(covered), length):
            # Gaps up to a wall thickness are junctions with crossing walls, not finishable surface.
            if hi - lo > gap_ok + TOL:
                issues.append(Issue(severity="warning", element=wall.source_id,
                                    message=f"wall '{wall.name}' {side} face: {hi - lo:.2f} m "
                                            f"(from {lo:.2f} m) bounds no room; not estimated"))
    return out


def _face(wall: Wall, side: str, space: Space | None, space_id: str | None, lo: float, hi: float,
          base: float, height: float, b: Building, suffix: str) -> WallFace:
    cuts = []
    for o in b.openings:
        if o.wall_id != wall.id:
            continue
        x0, x1 = max(o.offset, lo), min(o.offset + o.width, hi)
        z0, z1 = max(wall.base_z + o.sill, base), min(wall.base_z + o.sill + o.height, base + height)
        if x1 - x0 > TOL and z1 - z0 > TOL:
            cuts.append(OpeningCut(opening_id=o.id, source_id=o.source_id, kind=o.kind,
                                   x=x0 - lo, y=z0 - base, width=x1 - x0, height=z1 - z0))
    where = space.name if space else "exterior"
    return WallFace(
        id=f"{wall.id}/{side}/{space_id or 'exterior'}{suffix}",
        label=f"{wall.name} ({side}) - {where}{suffix}",
        wall_id=wall.id, side=side, space_id=space_id, exterior=space is None,
        start=lo, end=hi, base_z=base, height=height, openings=cuts,
        source_ids=[wall.source_id] + ([space.source_id] if space else []),
    )


def _ceiling(s: Space) -> Ceiling:
    pts = drop_collinear(s.footprint)
    edges = list(_edges(pts))
    lengths = [math.dist(a, c) for a, c in edges]
    rectangular = len(pts) == 4 and all(
        abs(_dot(_sub(c1, a1), _sub(c2, a2))) < TOL * max(lengths)
        for (a1, c1), (a2, c2) in zip(edges, edges[1:] + edges[:1], strict=True))
    if rectangular:
        width, length = sorted(lengths[:2])
    else:
        # Bounding rectangle aligned with the longest edge; the layout plug-in flags this.
        a, c = edges[lengths.index(max(lengths))]
        ux, uy = _unit(_sub(c, a))
        along = [p[0] * ux + p[1] * uy for p in pts]
        across = [-p[0] * uy + p[1] * ux for p in pts]
        width, length = sorted([max(along) - min(along), max(across) - min(across)])
    return Ceiling(id=f"{s.id}/ceiling", label=f"{s.name} ceiling", space_id=s.id,
                   area=polygon_area(pts), width=width, length=length,
                   rectangular=rectangular, source_ids=[s.source_id])


def polygon_area(pts: list[Point2]) -> float:
    return abs(sum(a[0] * c[1] - c[0] * a[1] for a, c in _edges(pts))) / 2


def _edges(pts: list[Point2]):
    return zip(pts, pts[1:] + pts[:1], strict=True)


def drop_collinear(pts: list[Point2]) -> list[Point2]:
    out = []
    for i, p in enumerate(pts):
        prev, nxt = pts[i - 1], pts[(i + 1) % len(pts)]
        cross = (p[0] - prev[0]) * (nxt[1] - p[1]) - (p[1] - prev[1]) * (nxt[0] - p[0])
        if abs(cross) > 1e-9:
            out.append(p)
    return out


def _merge(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for lo, hi in sorted(intervals):
        if out and lo <= out[-1][1] + TOL:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def _gaps(covered: list[tuple[float, float]], length: float) -> list[tuple[float, float]]:
    edges = [0.0, *[v for iv in covered for v in iv], length]
    return [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2) if edges[i + 1] - edges[i] > TOL]


def _sub(a: Point2, b: Point2) -> Point2:
    return (a[0] - b[0], a[1] - b[1])


def _dot(a: Point2, b: Point2) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _unit(v: Point2) -> Point2:
    d = math.hypot(*v)
    return (v[0] / d, v[1] / d)
