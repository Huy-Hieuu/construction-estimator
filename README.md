# construction-estimator

Quantity takeoff and per-trade cost estimation from building models.
A building model (IFC today) is read into a normalized building representation, each trade runs its own versioned rule set on a shared rule engine, and prices are applied afterwards to produce cost sheets.
Every quantity can be traced back to its formula, rule-set version, parameters and the model elements it was measured from.

The MVP covers two trades: **paint** and **drywall** (area estimate and a real sheet layout with cutting and offcut reuse, side by side).

> **All shipped rules and prices are synthetic and UNVALIDATED.**
> They exist to demonstrate the engine, not to estimate real jobs.
> See [docs/assumptions.md](docs/assumptions.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 and the dependencies, including IfcOpenShell).

```sh
git clone https://github.com/Huy-Hieuu/construction-estimator.git && cd construction-estimator
uv run estimator
```

Open http://127.0.0.1:8000.

## Demo walkthrough

1. **Open the sample.**
   On the home page click *Open the sample*: a one-storey house generated as a real IFC4 file ([samples/house.ifc](samples/house.ifc), source in [estimator/sample_ifc.py](estimator/sample_ifc.py)).
   Or upload your own `.ifc` or normalized `.json`.
2. **Model tab.**
   Orbit the actual IFC geometry, pick a wall, door, window or room, and inspect its source GlobalId.
   Switch to *Paint surfaces* or *Drywall faces* to see the derived takeoff faces, with openings deducted.
   Toggle ceiling overlays or room volumes separately. Keyboard: focus the viewer, use arrows to orbit and +/- to zoom.
   What was extracted: rooms, walls, doors and windows, and the wall faces and ceilings derived per room, each with its IFC GlobalId.
   Data that could not be used is listed as a note instead of being guessed (the sample has one: its floor slab is not used by any trade yet).
3. **Cost sheet tab.**
   Select a material name to highlight the surfaces feeding that line in 3D; quantity links still open the calculation trace.
   One table per trade: calculated quantity, allowance (waste, damage, rounding), purchase quantity, unit price, total.
   Drywall shows the area method and the sheet layout side by side with the difference explained.
4. **Click any quantity** to drill down through the calculation: rule, formula, the formula with values, rule-set version, parameters (with unit conversion) and per-surface values down to the source elements.
5. **Rules & prices tab.**
   Change coats, coverage, sheet size, wall sheet orientation, waste and damage allowances, which drywall method is bought, or any unit price; save and the estimate reruns.
   The rule files are not modified.
6. **Drywall layout tab.**
   Every wall face and ceiling with its sheets drawn: colour = sheet, dashed = piece cut from a reused offcut, white = door or window cut out.
7. Download the cost sheet as CSV, or the normalized model as JSON.

Measurements default to **US units** (ft / ft²). The header toggle persists the US/metric preference and converts
cost-sheet quantities, unit prices and CSV exports together; currency totals do not change. Purchase rounding remains
in the original package units. Rules are edited in the explicit units shown on the form; formula substitutions retain
engine units so they can be checked directly.

The home page includes a live sample IFC preview and the Model → Extraction → Trade rules → Cost sheet pipeline.
`GET /p/{id}/geometry` returns source IFC triangles in world-space metres, derived takeoff faces and per-line source links.
IFC triangulation is retained in memory when a model is uploaded; no external rendering service or CDN is needed.
Normalized JSON uploads have no source IFC mesh and show explicitly labelled derived surfaces instead.
The viewer uses vendored Three.js 0.170.0 (MIT; license under `estimator/web/static/vendor/`).

| Cost sheet | Calculation drill-down | Drywall layout |
|---|---|---|
| ![Cost sheet](docs/screenshots/estimate.png) | ![Trace](docs/screenshots/trace.png) | ![Layout](docs/screenshots/layout.png) |

## Develop

```sh
uv run pytest            # unit + integration tests
uv run ruff check
uv run python -m estimator.sample_ifc samples/house.ifc   # regenerate the sample IFC
```

CI runs lint and tests on every pull request.

## Repository

```
estimator/
  model.py            normalized building model (Pydantic)
  adapters/           file readers -> Building (ifc.py on IfcOpenShell, JSON)
  geometry.py         2D polygon helpers
  surfaces.py         wall faces per room, ceilings (what trades estimate)
  engine/             trade-agnostic rule engine: rule sets, safe formulas, units, runner + trace
  trades/             trade plug-in steps (drywall sheet layout)
  pricing.py          price book, cost sheets
  estimate.py         the pipeline
  web/                FastAPI + Jinja UI
rules/                paint.yaml, drywall.yaml, prices.yaml (versioned data, UNVALIDATED)
samples/              house.ifc and its normalized house.json
tests/
docs/                 architecture.md, assumptions.md
```

Read [docs/architecture.md](docs/architecture.md) for the design, the hard problems and how to add a trade.
