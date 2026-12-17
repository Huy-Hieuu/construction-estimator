import pytest

from estimator.model import Building, Opening, Space, Wall


@pytest.fixture
def one_room() -> Building:
    """A 4 x 3 m room, 2.5 m high, walls 0.2 m thick drawn around it, one door and one window."""
    t, h = 0.2, 2.5
    a, b, c, d = (-0.1, -0.1), (4.1, -0.1), (4.1, 3.1), (-0.1, 3.1)
    walls = [Wall(id=n, source_id=f"src-{n}", name=n, start=s, end=e, thickness=t, base_z=0, height=h)
             for n, s, e in (("S", a, b), ("E", b, c), ("N", c, d), ("W", d, a))]
    return Building(
        name="one room", source="test",
        spaces=[Space(id="R", source_id="src-R", name="Room", footprint=[(0, 0), (4, 0), (4, 3), (0, 3)],
                      base_z=0, height=h)],
        walls=walls,
        openings=[
            Opening(id="D", source_id="src-D", kind="door", wall_id="S", offset=1.0, width=0.9, sill=0, height=2.0),
            Opening(id="Win", source_id="src-Win", kind="window", wall_id="N", offset=1.0, width=1.2, sill=1.0,
                    height=1.0),
        ],
    )
