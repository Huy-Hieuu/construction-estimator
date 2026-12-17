"""Normalized building model: the only shape trade modules ever see.

All lengths are metres, all coordinates are world coordinates (x, y plan, z up).
Every element keeps `source_id` (e.g. the IFC GlobalId) so any estimated
quantity can be traced back to the element in the original model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from estimator.geometry import Point2, drop_collinear, polygon_area


class Issue(BaseModel):
    """Missing or unusable data, reported instead of guessed."""

    severity: Literal["warning", "error"]
    element: str | None = None  # source id of the element concerned
    message: str


class Level(BaseModel):
    id: str
    name: str
    elevation: float


class Space(BaseModel):
    id: str
    source_id: str
    name: str
    level_id: str | None = None
    footprint: list[Point2] = Field(min_length=3)  # polygon outline; a repeated closing point is tolerated
    base_z: float
    height: float = Field(gt=0)

    @model_validator(mode="after")
    def _has_area(self) -> Space:
        if len(drop_collinear(self.footprint)) < 3 or polygon_area(self.footprint) <= 1e-9:
            raise ValueError(f"space {self.id} footprint encloses no area")
        return self


class Wall(BaseModel):
    """A straight wall, described by its centreline from `start` to `end`."""

    id: str
    source_id: str
    name: str
    level_id: str | None = None
    start: Point2
    end: Point2
    thickness: float = Field(gt=0)
    base_z: float
    height: float = Field(gt=0)

    @model_validator(mode="after")
    def _non_zero_length(self) -> Wall:
        if self.start == self.end:
            raise ValueError(f"wall {self.id} has zero length")
        return self


class Opening(BaseModel):
    """A rectangular hole in a wall, in the wall's own coordinates.

    `offset` is measured along the wall centreline from `start`, `sill` from the wall base.
    """

    id: str
    source_id: str
    kind: Literal["door", "window", "opening"]
    wall_id: str
    offset: float = Field(ge=0)
    width: float = Field(gt=0)
    sill: float = Field(ge=0)
    height: float = Field(gt=0)


class Building(BaseModel):
    name: str
    source: str  # what the model was read from, e.g. "ifc:house.ifc"
    levels: list[Level] = []
    spaces: list[Space] = []
    walls: list[Wall] = []
    openings: list[Opening] = []
    issues: list[Issue] = []

    @model_validator(mode="after")
    def _references_resolve(self) -> Building:
        ids = [e.id for e in [*self.levels, *self.spaces, *self.walls, *self.openings]]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate element ids: {sorted(dupes)}")
        walls = {w.id for w in self.walls}
        for o in self.openings:
            if o.wall_id not in walls:
                raise ValueError(f"opening {o.id} references unknown wall {o.wall_id}")
        return self
