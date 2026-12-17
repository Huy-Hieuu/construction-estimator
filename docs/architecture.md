# Architecture

## Pipeline

```mermaid
flowchart LR
  F[IFC / JSON file] --> A[Adapter]
  A --> B[Building model]
  B --> S[Surfaces: wall faces per room, ceilings]
  S --> E1[Rule engine + paint.yaml]
  S --> E2[Rule engine + drywall.yaml + layout plug-in]
  E1 --> Q[Quantities + trace]
  E2 --> Q
  Q --> P[Price book]
  P --> C[Cost sheets]
```

One Python 3.12 process.
No microservices: the layers are modules with plain function interfaces, so they can be split later if a real need appears.

| Layer | Module | Knows about |
|---|---|---|
| Extraction | `estimator/adapters/` | one file format each; outputs `Building` |
| Normalized model | `estimator/model.py` | levels, spaces, walls, openings, issues |
| Surfaces | `estimator/surfaces.py` | geometry only: which room each wall face bounds |
| Rule engine | `estimator/engine/` | nothing about construction |
| Trades | `rules/*.yaml`, `estimator/trades/` | one trade each |
| Pricing | `estimator/pricing.py`, `rules/prices.yaml` | materials and prices only |
| UI | `estimator/web/` | renders the above |

## Technology choices

**Geometry and BIM input: IfcOpenShell.**
It reads IFC2X3/IFC4/IFC4X3, exposes the semantic graph (walls, openings, spaces, storeys, property sets) and evaluates geometry with Open CASCADE (OCC) as its kernel, so Open CASCADE is used, behind a maintained API.
Pip wheels exist for macOS arm64 and Linux x86_64 (verified locally and in CI).
Alternatives considered:
- *pythonocc-core* (raw OCC bindings): the right tool for STEP/BREP solids, but it has no building semantics (no idea what a wall or a room is) and is mainly distributed through conda. It is the natural basis for a future STEP adapter.
- *web-ifc* (JS) and *xBIM* (.NET): good IFC readers, but in other ecosystems than the rest of the stack.
- DWG needs the ODA SDK (commercial); Revit needs an export to IFC or the Autodesk Platform Services APIs. Both fit behind the adapter interface without touching anything downstream.

**Rule engine: a small in-house engine over YAML rule sets.**
Existing engines were reviewed: Drools (JVM, heavy, rule authoring in DRL), GoRules ZEN (decision tables and expressions, good editor, Rust core with Python bindings), json-logic and durable_rules / business-rules (condition-action rules).
They are built for decisions (pick a branch), while estimating is mostly a dataflow of quantities.
The requirements here are specific: per-item evaluation over model collections, aggregation, unit handling, geometric plug-in steps, and a trace for every value that ends at model element ids.
Those fit in about 700 lines that a reviewer can read end to end.
Decision tables (for example a GoRules model to pick a board type per room type) can be added later as one more function or plug-in step.

**Web: FastAPI + server-rendered Jinja2**, no JavaScript build.
The UI exists to drive and inspect the engine, not to be a product UI yet.

## Domain model

`Building` (`estimator/model.py`) is the only thing trades see.
Everything is in metres and world coordinates.

- `Level`: id, name, elevation.
- `Space` (room): footprint polygon, base, height.
- `Wall`: straight centreline start/end, thickness, base, height.
- `Opening`: door / window / empty opening hosted on a wall, as offset along the wall, width, sill, height.
- `Issue`: data that is missing or unusable, with the source element id, reported instead of guessed.

Every element keeps `source_id` (the IFC GlobalId).
The sample's normalized form is [samples/house.json](../samples/house.json); the JSON adapter accepts that format directly, so models from any other tool can be fed in by producing it.

`estimator/surfaces.py` derives what finishing trades actually estimate:
- `WallFace`: one side of one wall where it bounds one room, with the openings that pierce it (in face coordinates).
  A long wall bordering two rooms gives two faces on that side; a partition gives one face per room on each side; a side with no room is an exterior face.
- `Ceiling`: one per room, from the footprint (area, bounding rectangle, rectangular or not).

## Rule engine

A rule set is a versioned data file.
Excerpt from [rules/paint.yaml](../rules/paint.yaml):

```yaml
id: paint
version: 0.1.0
parameters:
  coats: {value: 2, unit: "1", min: 1, max: 5, label: Finish coats}
  coverage: {value: 350, unit: ft2/gal, to: m2/L, min: 1}
  waste_pct: {value: 10, unit: "%", to: "1"}
inputs:
  wall_faces: [length, height, gross_area, opening_area, exterior]
items:
  wall_faces:
    where: not exterior
    rules:
      - {id: net_area, formula: gross_area - opening_area, unit: m2}
rules:
  - {id: wall_area, formula: sum(wall_faces.net_area), unit: m2}
  - {id: wall_paint_gal, formula: "convert(wall_area * coats / coverage, 'L', 'gal')", unit: gal}
  - {id: wall_paint_purchase, formula: ceil(wall_paint_gal * (1 + waste_pct)), unit: gal}
outputs:
  - {material: paint_wall_finish, net: wall_paint_gal, purchase: wall_paint_purchase, unit: gal}
```

What the engine does (`estimator/engine/`):
- **Load and validate** (`ruleset.py`): schema check, every name a formula uses must be a parameter, an item field, a rule or a plug-in output; dependency cycles are rejected with their path (`a -> b -> a`); units must parse and parameter units must be convertible.
- **Safe formulas** (`expr.py`): parsed with Python's `ast` and walked by hand against a whitelist (arithmetic, comparisons, `and`/`or`/`not`, `x if c else y`, `ceil floor round min max abs sqrt sum count convert`).
  No `eval`, no attribute access on objects (`wall_faces.net_area` is a plain name lookup), no calls outside the whitelist.
- **Order**: rules are topologically sorted, so a rule set is written in whatever order reads best.
- **Stages**: parameters, then per-item rules for each collection (filtered by `where`), then plug-in steps, then total rules, then outputs.
- **Conditions**: `where` filters items; `when` / `else` on a rule gives an alternative value, and the trace says which branch was taken.
- **Units** (`units.py`): parameters are entered in the unit the expert thinks in (`ft2/gal`, `in`, `%`) and converted to the unit formulas use (`to:`).
  `convert()` is available in formulas and refuses incompatible dimensions.
  Count units (sheet, box, roll) are distinct dimensions.
- **Versioning**: the rule set's `id` and `version` are stamped on every trace entry and shown on the cost sheet.
- **Trace** (`runner.py`): every parameter, item input, rule value and plug-in value is a `TraceEntry` with its formula, inputs (each linking to its own entry), the item it belongs to and that item's source ids.
  The UI drill-down is a walk over these links.

**Plug-in steps** handle what formulas should not.
The drywall sheet layout is a registered Python function (`estimator/trades/drywall_layout.py`) that a rule set invokes by name with chosen collections and parameters.
Its outputs (`layout.sheets`, `layout.waste_area`, ...) are ordinary values for the total rules, so experts still decide how they are used (allowances, which method is bought).

## Drywall: area method vs sheet layout

- **Area method** (pure rules): net board area / sheet area, plus a flat waste and damage allowance, rounded up.
- **Layout method** (plug-in): each surface is tiled with sheet-sized cells (horizontal or vertical on walls, long edge along the room on ceilings).
  An opening that crosses a cell from side to side splits it; one that only bites into it is cut out of a full piece (notch waste).
  All pieces of the job are then cut largest first from the best-fitting reusable offcut, otherwise from a new sheet, with guillotine cuts that keep the largest leftover.
  Offcuts below a minimum size are waste.
- The UI shows both numbers and splits the layout's real waste into notches, unusable offcuts and leftovers, so the difference with the flat allowance is explained, not just reported.
- The heuristic is deterministic and not optimal.
  Better packing (search, real cutting patterns, joint placement rules over studs) can replace the plug-in without changing the rule set.

## Adding a trade

Flooring, as an example:
1. Add the item collection it needs to `estimate.collections()` if it is missing (for flooring: `floors` from space footprints, plus `thresholds` from doors).
2. Write `rules/flooring.yaml`: parameters (plank size, waste, underlay roll width), item rules, totals, outputs mapped to price book materials.
3. If it needs geometry beyond formulas (plank layout and stagger), register a plug-in step in `estimator/trades/flooring_layout.py`, like the drywall one.
4. Add its materials to the price book and its id to `TRADES`.
5. Test it the way `tests/test_trades.py` tests paint and drywall: hand-computed quantities on a tiny model, then the sample house.

The engine, the surfaces, pricing and the UI do not change.
Plumbing and framing need new extraction (pipe segments and fittings; stud layout from wall faces and openings), not new engine features.

## The hard problems

- **Messy geometry.**
  Real models have overlapping walls, walls that stop short, rooms drawn to wall centrelines instead of faces, curved walls, slanted ceilings and openings without hosts.
  The surface derivation therefore works from geometry with tolerances (a room edge within 2 cm of a wall face bounds it) and reports what it cannot place instead of guessing.
  Each new real model will add cases; the issue list is how they surface.
- **Wall faces vs rooms.**
  Finishes are bought per room side, not per wall.
  One wall can face five rooms on one side and the outside on the other; a partition belongs to two rooms.
  Getting that split right decides paint and drywall quantities more than any formula does.
  IFC space boundaries (`IfcRelSpaceBoundary`) would help when present, but many exports omit or corrupt them, so geometry is the primary source here.
- **Openings.**
  They must be deducted per face (both sides of a partition), and whether small openings are deducted at all is a trade convention, not geometry.
- **Rule ownership.**
  The rules belong to estimators, not developers.
  Keeping them as reviewed, versioned data files with tests (expected quantities on reference models) is the core of the product; the engine is the easy part.
  A visual rule editor is a later option; the data format is already editor-friendly.
- **Validation data.**
  Without real past jobs (model plus the cost sheet an estimator produced), accuracy cannot be measured.
  The first step with real data is a regression set of such jobs.

## Known limits of this MVP

- Straight walls only; walls without an IFC `Axis` representation are skipped and reported.
- Rectangular openings only; ceiling layout of non-rectangular rooms uses the bounding rectangle (flagged).
- One estimate per project in memory; projects are lost on restart. No auth, no persistence, no deployment.
- Price book and rule sets are loaded from the repository's `rules/` folder.
