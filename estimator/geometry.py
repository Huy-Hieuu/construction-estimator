"""Plain 2D polygon helpers shared by the model, the surfaces and the adapters."""

from __future__ import annotations

Point2 = tuple[float, float]


def edges(pts: list[Point2]):
    return zip(pts, pts[1:] + pts[:1], strict=True)


def polygon_area(pts: list[Point2]) -> float:
    return abs(sum(a[0] * c[1] - c[0] * a[1] for a, c in edges(pts))) / 2


def drop_collinear(pts: list[Point2]) -> list[Point2]:
    """Remove repeated points (including a closing copy of the first) and points on a straight edge."""
    pts = [p for i, p in enumerate(pts) if p != pts[i - 1]] or pts[:1]
    out = []
    for i, p in enumerate(pts):
        prev, nxt = pts[i - 1], pts[(i + 1) % len(pts)]
        cross = (p[0] - prev[0]) * (nxt[1] - p[1]) - (p[1] - prev[1]) * (nxt[0] - p[0])
        if abs(cross) > 1e-9:
            out.append(p)
    return out
