"""Drywall sheet layout and cutting: a plug-in step the drywall rule set calls.

Heuristic (deterministic, not optimal):
1. Each surface (wall face or ceiling) is tiled by a grid of sheet-sized cells,
   remainders in the last column/row.
2. Openings that cross a cell from side to side split it into smaller pieces;
   openings that only bite into a cell are cut out of a full piece (notch waste).
3. All pieces of the job, largest first, are cut from the best-fitting reusable
   offcut, else from a new sheet (first-fit decreasing with best-fit offcuts).
   Each cut is guillotine: the stock leftover splits into two rectangles, keeping
   the split that leaves the larger offcut. Offcuts narrower than `min_offcut`
   (or all offcuts when reuse is off) are waste.
"""

from __future__ import annotations

from dataclasses import dataclass

from estimator.engine.ruleset import Plugin, register_plugin
from estimator.engine.runner import Item, PluginResult
from estimator.model import Issue

EPS = 1e-6


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def area(self) -> float:
        return self.w * self.h


@dataclass
class Piece:
    surface: int
    rect: Rect
    notch: float = 0.0  # area cut out of this piece for an opening
    sheet: int = 0
    from_offcut: bool = False
    rotated: bool = False


@dataclass
class Offcut:
    w: float
    h: float
    sheet: int


def surface_pieces(width: float, height: float, holes: list[Rect], cell_w: float, cell_h: float,
                   surface: int = 0) -> list[Piece]:
    pieces = []
    for x, w in _steps(width, cell_w):
        for y, h in _steps(height, cell_h):
            parts = [Rect(x, y, w, h)]
            for hole in holes:
                parts = [q for p in parts for q in _cut(p, hole)]
            # What is left of a hole inside a kept piece is cut out of it on site: notch waste.
            pieces += [Piece(surface, r, sum(_overlap(r, hole) for hole in holes)) for r in parts]
    return pieces


def _steps(total: float, size: float) -> list[tuple[float, float]]:
    out, pos = [], 0.0
    while total - pos > EPS:
        step = min(size, total - pos)
        out.append((pos, step))
        pos += step
    return out


def _overlap(a: Rect, b: Rect) -> float:
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return w * h if w > EPS and h > EPS else 0.0


def _cut(r: Rect, hole: Rect) -> list[Rect]:
    """Split a piece around an opening that crosses it; keep it whole if the opening only bites into it."""
    x0, x1 = max(r.x, hole.x), min(r.x + r.w, hole.x + hole.w)
    y0, y1 = max(r.y, hole.y), min(r.y + r.h, hole.y + hole.h)
    if x1 - x0 <= EPS or y1 - y0 <= EPS:
        return [r]
    spans_w = x0 <= r.x + EPS and x1 >= r.x + r.w - EPS
    spans_h = y0 <= r.y + EPS and y1 >= r.y + r.h - EPS
    if spans_w and spans_h:
        return []
    if spans_w:
        parts = [Rect(r.x, r.y, r.w, y0 - r.y), Rect(r.x, y1, r.w, r.y + r.h - y1)]
    elif spans_h:
        parts = [Rect(r.x, r.y, x0 - r.x, r.h), Rect(x1, r.y, r.x + r.w - x1, r.h)]
    else:
        return [r]
    return [q for q in parts if q.w > EPS and q.h > EPS]


def pack(pieces: list[Piece], stock: list[tuple[float, float]], min_offcut: float, reuse: bool) -> dict:
    """Assign every piece to a sheet. `stock[i]` is the new-sheet (w, h) for surface i."""
    pool: list[Offcut] = []
    sheets = 0
    discarded = 0.0
    order = sorted(range(len(pieces)), key=lambda i: (-pieces[i].rect.area, pieces[i].surface, i))
    for i in order:
        p = pieces[i]
        pw, ph = p.rect.w, p.rect.h
        best = None
        if reuse:
            fits = [(o.w * o.h, k) for k, o in enumerate(pool) if _fits(pw, ph, o.w, o.h)]
            best = min(fits)[1] if fits else None
        if best is not None:
            o = pool.pop(best)
            sw, sh, p.sheet, p.from_offcut = o.w, o.h, o.sheet, True
        else:
            sheets += 1
            (sw, sh), p.sheet = stock[p.surface], sheets
        if not (pw <= sw + EPS and ph <= sh + EPS):
            pw, ph, p.rotated = ph, pw, True
        # Guillotine split; keep the cut that leaves the biggest single offcut.
        a = [(sw - pw, sh), (pw, sh - ph)]
        b = [(sw - pw, ph), (sw, sh - ph)]
        for w, h in max(a, b, key=lambda s: max(w * h for w, h in s)):
            if w <= EPS or h <= EPS:
                continue
            if reuse and min(w, h) >= min_offcut - EPS:
                pool.append(Offcut(w, h, p.sheet))
            else:
                discarded += w * h
    return {"sheets": sheets, "offcut_waste": discarded, "leftover_area": sum(o.w * o.h for o in pool)}


def _fits(pw: float, ph: float, w: float, h: float) -> bool:
    return (pw <= w + EPS and ph <= h + EPS) or (ph <= w + EPS and pw <= h + EPS)


def sheet_layout(items: dict[str, list[Item]], params: dict) -> PluginResult:
    sw, sl = params["sheet_width"], params["sheet_length"]
    vertical = params["wall_orientation"] == "vertical"
    surfaces, pieces, stock, issues = [], [], [], []
    for coll in ("wall_faces", "ceilings"):
        for item in items.get(coll, []):
            s = item.payload
            if coll == "wall_faces":
                width, height, holes = s.length, s.height, [Rect(o.x, o.y, o.width, o.height)
                                                             for o in s.openings]
                cell = (sw, sl) if vertical else (sl, sw)
            else:
                width, height, holes = s.length, s.width, []
                cell = (sl, sw)  # long sheet edge along the long room side
                if not s.rectangular:
                    issues.append(Issue(severity="warning", element=s.source_ids[0],
                                        message=f"{s.label}: room is not rectangular; layout covers its "
                                                "bounding rectangle, so sheets are overestimated"))
            idx = len(surfaces)
            own = surface_pieces(width, height, holes, *cell, surface=idx)
            # Face x runs along the wall direction; a left face looks mirrored from inside its room.
            surfaces.append({"id": item.id, "label": item.label, "kind": coll, "width": width,
                             "height": height, "holes": holes, "pieces": own,
                             "mirror": coll == "wall_faces" and s.side == "left"})
            pieces += own
            stock.append(cell)
    packed = pack(pieces, stock, params["min_offcut"], params["reuse_offcuts"])
    piece_area = sum(p.rect.area for p in pieces)
    notch = sum(p.notch for p in pieces)
    sheet_area = packed["sheets"] * sw * sl
    values = {
        "sheets": float(packed["sheets"]),
        "sheet_area": sheet_area,
        "covered_area": piece_area - notch,
        "waste_area": sheet_area - (piece_area - notch),
        "notch_waste": notch,
        "offcut_waste": packed["offcut_waste"],
        "leftover_area": packed["leftover_area"],
        "pieces": float(len(pieces)),
        "pieces_from_offcuts": float(sum(p.from_offcut for p in pieces)),
    }
    return PluginResult(values=values, detail={"surfaces": surfaces, "sheet": (sl, sw)}, issues=issues)


register_plugin(Plugin(
    name="drywall.sheet_layout",
    outputs={"sheets": "sheet", "sheet_area": "m2", "covered_area": "m2", "waste_area": "m2",
             "notch_waste": "m2", "offcut_waste": "m2", "leftover_area": "m2", "pieces": "piece",
             "pieces_from_offcuts": "piece"},
    fn=sheet_layout,
))
