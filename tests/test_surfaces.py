import pytest

from estimator.model import Building, Opening, Space, Wall
from estimator.surfaces import derive_surfaces


def test_one_room_faces_openings_and_ceiling(one_room):
    s = derive_surfaces(one_room)
    interior = [f for f in s.wall_faces if not f.exterior]
    assert len(interior) == 4 and all(f.space_id == "R" for f in interior)
    assert sorted(round(f.length, 6) for f in interior) == [3, 3, 4, 4]  # room edges, not centrelines
    assert sum(f.gross_area for f in interior) == pytest.approx(2 * (4 + 3) * 2.5)
    door = next(f for f in interior if f.wall_id == "S").openings[0]
    assert (door.opening_id, door.x, door.width, door.height) == ("D", pytest.approx(0.9), pytest.approx(0.9), 2.0)
    assert sum(f.opening_area for f in interior) == pytest.approx(0.9 * 2.0 + 1.2 * 1.0)
    exterior = [f for f in s.wall_faces if f.exterior]
    assert len(exterior) == 4 and all(f.space_id is None for f in exterior)
    (c,) = s.ceilings
    assert (c.area, c.width, c.length, c.rectangular) == (pytest.approx(12), pytest.approx(3), pytest.approx(4), True)
    assert c.source_ids == ["src-R"]
    assert s.issues == []


def test_shared_wall_splits_per_room_and_openings_show_on_both_sides():
    # Two rooms side by side, one partition between them with a door, one long wall along both.
    rooms = [Space(id="A", source_id="a", name="A", footprint=[(0, 0), (2.95, 0), (2.95, 3), (0, 3)], base_z=0,
                   height=2.5),
             Space(id="B", source_id="b", name="B", footprint=[(3.05, 0), (6, 0), (6, 3), (3.05, 3)], base_z=0,
                   height=2.4)]
    walls = [Wall(id="long", source_id="l", name="long", start=(0, -0.1), end=(6, -0.1), thickness=0.2, base_z=0,
                  height=2.7),
             Wall(id="mid", source_id="m", name="mid", start=(3, 0), end=(3, 3), thickness=0.1, base_z=0, height=2.7)]
    door = Opening(id="d", source_id="d", kind="door", wall_id="mid", offset=1, width=0.8, sill=0, height=2.1)
    s = derive_surfaces(Building(name="x", source="t", spaces=rooms, walls=walls, openings=[door]))
    long_faces = {f.space_id: f for f in s.wall_faces if f.wall_id == "long" and not f.exterior}
    assert long_faces["A"].length == pytest.approx(2.95) and long_faces["B"].length == pytest.approx(2.95)
    # Face height stops at each room's ceiling, not the wall top.
    assert (long_faces["A"].height, long_faces["B"].height) == (2.5, 2.4)
    mid = [f for f in s.wall_faces if f.wall_id == "mid"]
    assert {f.space_id for f in mid} == {"A", "B"}
    assert all(len(f.openings) == 1 and f.opening_area == pytest.approx(1.68) for f in mid)
    # The 0.1 m between the rooms is the partition's junction, not an unestimated surface.
    assert s.issues == []


def test_closing_point_is_tolerated_and_degenerate_rooms_are_rejected():
    ring = Space(id="R", source_id="r", name="R", footprint=[(0, 0), (4, 0), (4, 3), (0, 3), (0, 0)], base_z=0,
                 height=2.5)
    (c,) = derive_surfaces(Building(name="x", source="t", spaces=[ring])).ceilings
    assert (c.area, c.rectangular) == (pytest.approx(12), True)
    with pytest.raises(ValueError, match="encloses no area"):
        Space(id="F", source_id="f", name="F", footprint=[(0, 0), (1, 0), (2, 0)], base_z=0, height=2)


def test_unbounded_face_part_and_roomless_space_are_reported():
    room = Space(id="A", source_id="a", name="A", footprint=[(0, 0), (2, 0), (2, 2), (0, 2)], base_z=0, height=2.5)
    wall = Wall(id="w", source_id="w", name="w", start=(0, -0.1), end=(5, -0.1), thickness=0.2, base_z=0, height=2.5)
    lone = Space(id="L", source_id="l", name="Lonely", footprint=[(10, 10), (12, 10), (11, 12)], base_z=0, height=2)
    s = derive_surfaces(Building(name="x", source="t", spaces=[room, lone], walls=[wall]))
    messages = " | ".join(i.message for i in s.issues)
    assert "3.00 m" in messages and "bounds no room" in messages
    assert "Lonely" in messages
    tri = next(c for c in s.ceilings if c.space_id == "L")
    assert not tri.rectangular and tri.area == pytest.approx(2)
