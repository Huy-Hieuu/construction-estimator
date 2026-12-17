import math

import pytest

from estimator.engine.units import convert
from estimator.estimate import estimate, load_default_pricebook, load_rulesets
from estimator.trades.drywall_layout import Rect, pack, surface_pieces

FT = 0.3048
SHEET_W, SHEET_L = 4 * FT, 8 * FT  # 1.2192 x 2.4384 m


def test_paint_quantities_match_hand_calculation(one_room):
    e = estimate(one_room, load_rulesets(), load_default_pricebook())
    v = e.runs["paint"].values
    walls = 2 * (4 + 3) * 2.5 - (0.9 * 2.0 + 1.2 * 1.0)  # 32 m2
    ceiling = 12.0
    cov = 350 * FT**2 / 3.785411784  # m2 per litre
    primer_cov = 300 * FT**2 / 3.785411784
    to_gal = 1 / 3.785411784
    assert v["wall_area"] == pytest.approx(walls)
    assert v["wall_paint_gal"] == pytest.approx(walls * 2 / cov * to_gal)
    assert v["wall_paint_purchase"] == math.ceil(walls * 2 / cov * to_gal * 1.1) == 3
    assert v["ceiling_paint_purchase"] == math.ceil(ceiling * 2 / cov * to_gal * 1.1) == 1
    assert v["primer_purchase"] == math.ceil((walls + ceiling) / primer_cov * to_gal * 1.1) == 2

    no_ceiling = estimate(one_room, load_rulesets(), load_default_pricebook(),
                          {"paint": {"paint_ceilings": False, "primer_coats": 0}}).runs["paint"].values
    assert no_ceiling["ceiling_area"] == 0 and no_ceiling["ceiling_paint_purchase"] == 0
    assert no_ceiling["primer_purchase"] == 0


def test_drywall_area_method_matches_hand_calculation(one_room):
    v = estimate(one_room, load_rulesets(), load_default_pricebook()).runs["drywall"].values
    board = 32 + 12
    assert v["board_area"] == pytest.approx(board)
    assert v["area_sheets"] == pytest.approx(board / (SHEET_W * SHEET_L))
    assert v["area_purchase"] == math.ceil(board / (SHEET_W * SHEET_L) * 1.15)
    assert v["sheets_purchase"] == v["layout_purchase"] == math.ceil(v["layout.sheets"] * 1.03)
    assert v["screw_boxes_purchase"] == math.ceil(v["sheets_purchase"] * 32 / 1000)
    area = estimate(one_room, load_rulesets(), load_default_pricebook(), {"drywall": {"sheet_basis": "area"}})
    assert area.runs["drywall"].values["sheets_purchase"] == v["area_purchase"]


def _layout(width, height, holes, cell, reuse=True, min_offcut=12 * 0.0254):
    pieces = surface_pieces(width, height, holes, *cell)
    return pieces, pack(pieces, [cell], min_offcut, reuse)


def _balance(pieces, packed, sheet_area):
    """Every sheet bought ends up as hung board, cut-out notch, discarded offcut or leftover offcut."""
    hung = sum(p.rect.area for p in pieces)
    return packed["sheets"] * sheet_area, hung + packed["offcut_waste"] + packed["leftover_area"]


def test_layout_exact_fit_uses_whole_sheets_with_no_waste():
    pieces, packed = _layout(3 * SHEET_W, SHEET_L, [], (SHEET_W, SHEET_L))
    assert len(pieces) == 3 and packed == {"sheets": 3, "offcut_waste": 0, "leftover_area": 0}


def test_layout_4m_by_2_7m_wall_horizontal_hand_counted():
    # Cells: columns 2.4384 + 1.5616, rows 1.2192 + 1.2192 + 0.2616 -> 6 pieces.
    # Two full sheets; two 1.5616-wide pieces need two sheets (each leaves 0.8768 x 1.2192);
    # the 2.4384 x 0.2616 strip fits no offcut -> fifth sheet, whose 2.4384 x 0.9576 rest
    # takes the 1.5616 x 0.2616 strip. Area method would say 10.8 / 2.973 = 3.63 sheets.
    pieces, packed = _layout(4.0, 2.7, [], (SHEET_L, SHEET_W))
    assert len(pieces) == 6
    assert packed["sheets"] == 5
    assert sum(p.from_offcut for p in pieces) == 1
    total, accounted = _balance(pieces, packed, SHEET_W * SHEET_L)
    assert total == pytest.approx(accounted)


def test_layout_openings_split_or_notch_pieces():
    # Vertical sheets on a 2 sheet wide, 1 sheet high wall.
    window = Rect(0.2, 1.0, 0.6, 0.8)  # inside the first cell: piece kept whole, window area is notch waste
    door = Rect(SHEET_W, 0, SHEET_W, 2.0)  # spans the whole second cell width: only the strip above remains
    pieces = surface_pieces(2 * SHEET_W, SHEET_L, [window, door], SHEET_W, SHEET_L)
    assert len(pieces) == 2
    first, above_door = sorted(pieces, key=lambda p: p.rect.x)
    assert first.rect.area == pytest.approx(SHEET_W * SHEET_L) and first.notch == pytest.approx(0.48)
    assert (above_door.rect.y, above_door.rect.h) == (2.0, pytest.approx(SHEET_L - 2.0))
    assert above_door.notch == 0


def test_layout_notch_area_does_not_depend_on_opening_order():
    window = Rect(1.6, 0.2, 0.6, 0.8)  # bites into the piece
    door = Rect(0.2, 0, 0.9, SHEET_W)  # crosses it top to bottom and splits it
    net = SHEET_L * SHEET_W - window.area - door.area
    for holes in ([window, door], [door, window]):
        pieces = surface_pieces(SHEET_L, SHEET_W, holes, SHEET_L, SHEET_W)
        assert sum(p.rect.area - p.notch for p in pieces) == pytest.approx(net)
        assert sum(p.notch for p in pieces) == pytest.approx(window.area)


def test_layout_offcut_reuse_saves_sheets_and_respects_min_size():
    # Ten 0.5 m wide walls: each piece is a 0.5 x 2.4384 strip of a vertical sheet.
    cell = (SHEET_W, SHEET_L)
    pieces = [p for i in range(10) for p in surface_pieces(0.5, SHEET_L, [], *cell, surface=0)]
    with_reuse = pack(pieces, [cell], 0.3, True)["sheets"]
    pieces = [p for i in range(10) for p in surface_pieces(0.5, SHEET_L, [], *cell, surface=0)]
    without = pack(pieces, [cell], 0.3, False)["sheets"]
    assert (with_reuse, without) == (5, 10)  # two strips per sheet vs one
    # If the 0.7192 m rest is below the minimum offcut size it is waste.
    pieces = [p for i in range(10) for p in surface_pieces(0.5, SHEET_L, [], *cell, surface=0)]
    assert pack(pieces, [cell], 0.8, True)["sheets"] == 10


def test_layout_on_the_estimate_accounts_for_every_square_metre(one_room):
    v = estimate(one_room, load_rulesets(), load_default_pricebook()).runs["drywall"].values
    assert v["layout.covered_area"] == pytest.approx(v["board_area"])
    assert v["layout.sheet_area"] == pytest.approx(v["layout.covered_area"] + v["layout.notch_waste"]
                                                   + v["layout.offcut_waste"] + v["layout.leftover_area"])
    vertical = estimate(one_room, load_rulesets(), load_default_pricebook(),
                        {"drywall": {"wall_orientation": "vertical", "reuse_offcuts": False}})
    assert vertical.runs["drywall"].values["layout.pieces_from_offcuts"] == 0


def test_cost_sheet_prices_after_quantities(one_room):
    book = load_default_pricebook()
    e = estimate(one_room, load_rulesets(), book, price_overrides={"drywall_sheet": 20.0})
    lines = {line.material: line for s in e.sheets.values() for line in s.lines}
    sheet = lines["drywall_sheet"]
    assert sheet.total == pytest.approx(sheet.purchase * 20.0)
    paint = lines["paint_wall_finish"]
    assert paint.total == pytest.approx(paint.purchase * book.items["paint_wall_finish"].unit_price)
    assert paint.allowance == pytest.approx(paint.purchase - paint.net)
    assert e.total == pytest.approx(sum(line.total for line in lines.values()))
    assert all(line.problem is None for line in lines.values())
    assert convert(1, sheet.unit, sheet.price_unit) == 1
