# Assumptions

Nothing in this repository has been checked against real jobs, construction standards or supplier prices.
Every value below is **UNVALIDATED**: a plausible placeholder chosen to make the demo realistic.
Each must be confirmed or replaced by the people who own the estimate before the numbers are used for anything.

## Paint rule set (`rules/paint.yaml` 0.1.0) - UNVALIDATED

| Parameter | Value | Status |
|---|---|---|
| Finish coats | 2 | UNVALIDATED |
| Finish coverage per coat | 350 ft²/gal | UNVALIDATED |
| Primer coats | 1 | UNVALIDATED |
| Primer coverage per coat | 300 ft²/gal | UNVALIDATED |
| Waste allowance | 10 % | UNVALIDATED |
| Ceilings painted | yes, same finish paint coverage as walls | UNVALIDATED |
| Paint bought in | whole 1 gal cans (no 5 gal pails) | UNVALIDATED |
| Openings | every opening is deducted, whatever its size | UNVALIDATED |
| Scope | interior wall faces and ceilings only; no trim, doors, exterior | UNVALIDATED |

## Drywall rule set (`rules/drywall.yaml` 0.1.0) - UNVALIDATED

| Parameter | Value | Status |
|---|---|---|
| Sheet size | 4 x 8 ft, one board type everywhere | UNVALIDATED |
| Wall sheet orientation | horizontal | UNVALIDATED |
| Ceilings boarded | yes | UNVALIDATED |
| Smallest reusable offcut side | 12 in | UNVALIDATED |
| Offcut reuse | across the whole job, pieces may be rotated | UNVALIDATED |
| Area method cutting waste | 12 % | UNVALIDATED |
| Damage / breakage allowance | 3 % (both methods) | UNVALIDATED |
| Method bought by default | sheet layout | UNVALIDATED |
| Screws | 32 per sheet, boxes of 1000 | UNVALIDATED |
| Joint tape | 0.37 ft per ft² of board, 250 ft rolls | UNVALIDATED |
| Joint compound | 0.0125 gal per ft² of board, 4.5 gal buckets | UNVALIDATED |
| Not covered | corner bead, moisture-resistant board in wet rooms, double layers, fire-rated assemblies, labour | UNVALIDATED |

## Price book (`rules/prices.yaml` 0.1.0) - UNVALIDATED

| Material | Price | Status |
|---|---|---|
| Interior wall paint, eggshell, 1 gal | USD 38.00 / gal | UNVALIDATED |
| Ceiling paint, flat white, 1 gal | USD 32.00 / gal | UNVALIDATED |
| Drywall primer, 1 gal | USD 24.00 / gal | UNVALIDATED |
| Gypsum board 1/2 in, 4 x 8 ft | USD 16.50 / sheet | UNVALIDATED |
| Drywall screws, box of 1000 | USD 14.00 / box | UNVALIDATED |
| Paper joint tape, 250 ft roll | USD 6.00 / roll | UNVALIDATED |
| Premixed joint compound, 4.5 gal bucket | USD 21.00 / bucket | UNVALIDATED |

Material costs only: no labour, equipment, tax, delivery or markup.

## Geometry and extraction assumptions

These are engineering choices, not trade rules, but they change quantities and need review too.

- A wall face bounds a room where a room footprint edge lies within 2 cm of the face. Rooms (IfcSpace) are expected to be drawn to the finished wall faces.
- A stretch of wall face between two rooms that is no longer than the thickest wall in the model is a wall junction, not surface. Longer unbounded stretches are reported as issues and not estimated.
- A wall face is as high as the overlap of the wall and the room: finishes stop at the room's ceiling height.
- The ceiling of a room has the area of its floor footprint (flat ceilings).
- Exterior faces (no room on that side) are excluded by the rule sets' `where` conditions.
- Walls are straight; dimensions come from the evaluated IFC geometry along the wall's Axis representation. Walls without an Axis are skipped and reported.
- Openings are rectangles: the bounding box of the IfcOpeningElement, clipped to its host wall.
- Elements no trade uses yet (slabs, columns, ...) are listed as issues so nothing disappears silently.

## Open questions (to confirm with the client)

- Input formats: IFC only, or also DWG, Revit (RVT) or STEP?
- Existing calculation rules per trade, and who maintains them.
- Sample models and the cost sheets estimators produced for them (needed to measure accuracy).
- Material specifications and price sources; regional standards (US imperial assumed).
- Required accuracy, and whether labour and equipment belong in the estimate.
- Whether estimators need a visual rule editor or are comfortable with reviewed data files.
