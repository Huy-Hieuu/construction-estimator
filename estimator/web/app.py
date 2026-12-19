"""Web UI: upload a model, tune rules and prices, run the estimate, inspect every number."""

from __future__ import annotations

import csv
import io
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from estimator.adapters import AdapterError, load_model
from estimator.engine.ruleset import RuleSetError
from estimator.engine.runner import RunError, TraceEntry
from estimator.estimate import SAMPLES_DIR, Estimate, estimate, load_default_pricebook, load_rulesets
from estimator.model import Building
from estimator.web.display import DisplayUnits
from estimator.web.viewer import geometry_payload, ifc_meshes

HERE = Path(__file__).parent
MAX_UPLOAD = 50 * 1024 * 1024

app = FastAPI(title="Construction estimator")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

RULESETS = load_rulesets()
BOOK = load_default_pricebook()


@dataclass
class Project:
    id: str
    building: Building
    filename: str
    created: datetime
    geometry: dict | None = None
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    prices: dict[str, float] = field(default_factory=dict)

    def run(self) -> Estimate:
        return estimate(self.building, RULESETS, BOOK, self.overrides, self.prices)


# shortcut: projects live in memory and vanish on restart; add a database when users need saved projects.
PROJECTS: dict[str, Project] = {}


def fmt(value: Any, digits: int = 2) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return f"{int(value):,}"
        return f"{value:,.{digits}f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


templates.env.filters["fmt"] = fmt

_NAME = re.compile(r"'[^']*'|\"[^\"]*\"|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?")


def with_values(entry: TraceEntry) -> str:
    """The formula with each input replaced by its value: 'ceil(89 * (1 + 0.03))'."""
    values: dict[str, Any] = {i.name: i.value for i in entry.inputs}
    counts: dict[str, int] = {}
    for i in entry.inputs:  # collection inputs are listed per item as 'coll[label].field'
        if "[" in i.name:
            key = i.name.split("[")[0] + "." + i.name.rsplit(".", 1)[1]
            counts[key] = counts.get(key, 0) + 1

    def sub(m: re.Match) -> str:
        tok = m.group(0)
        if tok in counts:
            return f"[{counts[tok]} values]"
        if tok in values:
            v = values[tok]
            return repr(v) if isinstance(v, str) else fmt(v, 4)
        return tok

    return _NAME.sub(sub, entry.formula or "")


templates.env.filters["with_values"] = with_values
templates.env.filters["money"] = lambda v: f"{v:,.2f}"
templates.env.filters["dim"] = lambda v: f"{v:,.2f}"  # lengths and areas: fixed decimals so columns align
# Form inputs must round-trip through float(): no thousands separators, no trailing '.0'.
templates.env.filters["plain"] = lambda v: (
    (str(int(v)) if v.is_integer() else repr(v)) if isinstance(v, float) else str(v))


def page(request: Request, name: str, status: int = 200, **ctx: Any) -> HTMLResponse:
    ctx["display"] = DisplayUnits(request.cookies.get("units", "us"))
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def project(pid: str) -> Project:
    p = PROJECTS.get(pid)
    if p is None:
        raise HTTPException(404, "project not found (projects are kept in memory until the server restarts)")
    return p


def run_or_error(request: Request, p: Project) -> Estimate | HTMLResponse:
    try:
        return p.run()
    except (RuleSetError, RunError) as e:
        return page(request, "error.html", 400, project=p, message=str(e))


def _add(building: Building, filename: str, geometry: dict | None = None) -> RedirectResponse:
    pid = uuid.uuid4().hex[:8]
    PROJECTS[pid] = Project(pid, building, filename, datetime.now(UTC), geometry)
    return RedirectResponse(f"/p/{pid}", status_code=303)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return page(request, "home.html", projects=sorted(PROJECTS.values(), key=lambda p: p.created, reverse=True))


@app.post("/projects/sample")
def new_sample():
    return _add(load_model(SAMPLES_DIR / "house.ifc"), "house.ifc (sample)", sample_meshes())


@app.post("/projects/upload")
async def upload(request: Request, file: UploadFile):
    name = Path(file.filename or "").name
    data = await file.read(MAX_UPLOAD + 1)
    error = None
    if len(data) > MAX_UPLOAD:
        error = f"{name} is larger than {MAX_UPLOAD // 2**20} MB"
    elif not data:
        error = "the uploaded file is empty"
    else:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (name or "upload")
            path.write_bytes(data)
            try:
                # IFC geometry evaluation is CPU-bound; keep the event loop free for other requests.
                building = await run_in_threadpool(load_model, path)
                geometry = await run_in_threadpool(ifc_meshes, path) if path.suffix.lower() == ".ifc" else None
                return _add(building, name, geometry)
            except AdapterError as e:
                error = str(e)
    return page(request, "home.html", 400, error=error,
                projects=sorted(PROJECTS.values(), key=lambda p: p.created, reverse=True))


@lru_cache(maxsize=1)
def sample_meshes():
    return ifc_meshes(SAMPLES_DIR / "house.ifc")


@app.get("/sample/geometry")
def sample_geometry():
    return geometry_payload(sample_meshes(), estimate(load_model(SAMPLES_DIR / "house.ifc"), RULESETS, BOOK))


@app.get("/p/{pid}/geometry")
def project_geometry(pid: str):
    p = project(pid)
    try:
        return geometry_payload(p.geometry, p.run())
    except (RuleSetError, RunError) as e:
        raise HTTPException(400, str(e)) from None


@app.post("/preferences/units")
async def set_units(request: Request):
    form = await request.form()
    units = form.get("units")
    if units not in {"us", "metric"}:
        raise HTTPException(400, "choose US or metric units")
    target = str(form.get("next", "/"))
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        target = "/"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie("units", units, max_age=31536000, samesite="lax", httponly=True)
    return response


@app.get("/p/{pid}", response_class=HTMLResponse)
def model_page(request: Request, pid: str):
    p = project(pid)
    e = run_or_error(request, p)
    if isinstance(e, HTMLResponse):
        return e
    return page(request, "model.html", project=p, est=e, tab="model")


@app.get("/p/{pid}/model.json")
def model_json(pid: str):
    p = project(pid)
    # Header values must be latin-1 and quote-free; uploaded names may be anything.
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(p.filename).stem) or "model"
    return Response(p.building.model_dump_json(indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.json"'})


@app.get("/p/{pid}/rules", response_class=HTMLResponse)
def rules_page(request: Request, pid: str):
    p = project(pid)
    return page(request, "rules.html", project=p, rulesets=RULESETS, book=BOOK, tab="rules", errors=[],
                values=_current_values(p))


def _current_values(p: Project) -> dict[str, Any]:
    values = {f"{t}.{n}": p.overrides.get(t, {}).get(n, prm.value)
              for t, rs in RULESETS.items() for n, prm in rs.parameters.items()}
    values |= {f"price.{m}": p.prices.get(m, item.unit_price) for m, item in BOOK.items.items()}
    return values


@app.post("/p/{pid}/rules", response_class=HTMLResponse)
async def save_rules(request: Request, pid: str):
    p = project(pid)
    form = await request.form()
    overrides: dict[str, dict[str, Any]] = {}
    prices: dict[str, float] = {}
    errors = []
    for t, rs in RULESETS.items():
        for n, prm in rs.parameters.items():
            raw = form.get(f"{t}.{n}")
            if raw is None:
                continue
            try:
                value = prm.coerce(n, raw)
            except RuleSetError as e:
                errors.append(f"{rs.title}: {e}")
                continue
            if value != prm.coerce(n, prm.value):
                overrides.setdefault(t, {})[n] = value
    for m, item in BOOK.items.items():
        raw = form.get(f"price.{m}")
        if raw is None:
            continue
        try:
            price = float(raw)
            if not price >= 0 or price == float("inf"):
                raise ValueError
        except ValueError:
            errors.append(f"price of {item.label}: '{raw}' is not a price >= 0")
            continue
        if price != item.unit_price:
            prices[m] = price
    if errors:
        return page(request, "rules.html", 400, project=p, rulesets=RULESETS, book=BOOK, tab="rules",
                    errors=errors, values={**_current_values(p), **dict(form)})
    p.overrides, p.prices = overrides, prices
    return RedirectResponse(f"/p/{pid}/estimate", status_code=303)


@app.post("/p/{pid}/rules/reset")
def reset_rules(pid: str):
    p = project(pid)
    p.overrides, p.prices = {}, {}
    return RedirectResponse(f"/p/{pid}/rules", status_code=303)


@app.get("/p/{pid}/estimate", response_class=HTMLResponse)
def estimate_page(request: Request, pid: str):
    p = project(pid)
    e = run_or_error(request, p)
    if isinstance(e, HTMLResponse):
        return e
    return page(request, "estimate.html", project=p, est=e, book=BOOK, tab="estimate")


@app.get("/p/{pid}/estimate.csv")
def estimate_csv(request: Request, pid: str):
    p = project(pid)
    e = run_or_error(request, p)
    if isinstance(e, HTMLResponse):
        return e
    display = DisplayUnits(request.cookies.get("units", "us"))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["trade", "rule set version", "material", "description", "calculated quantity",
                "allowance (waste, damage, rounding)", "purchase quantity", "unit", "unit price",
                "price unit", "total", "currency", "trace key", "problem"])
    for s in e.sheets.values():
        for line in s.lines:
            w.writerow([s.trade, s.ruleset_version, line.material, line.description,
                        round(display.value(line.net, line.unit), 4),
                        round(display.value(line.allowance, line.unit), 4), display.value(line.purchase, line.unit),
                        display.unit(line.unit),
                        display.price(line.unit_price, line.price_unit) if line.unit_price is not None else None,
                        display.unit(line.price_unit),
                        None if line.total is None else round(line.total, 2), s.currency, line.purchase_key,
                        line.problem or ""])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="estimate-{pid}.csv"'})


@app.get("/p/{pid}/trace/{trade}", response_class=HTMLResponse)
def trace_page(request: Request, pid: str, trade: str, key: str):
    p = project(pid)
    e = run_or_error(request, p)
    if isinstance(e, HTMLResponse):
        return e
    run = e.runs.get(trade)
    if run is None or key not in run.trace:
        raise HTTPException(404, f"no calculation '{key}' in trade '{trade}'")
    return page(request, "trace.html", project=p, est=e, run=run, key=key, tab="estimate")


@app.get("/p/{pid}/layout", response_class=HTMLResponse)
def layout_page(request: Request, pid: str):
    p = project(pid)
    e = run_or_error(request, p)
    if isinstance(e, HTMLResponse):
        return e
    run = e.runs["drywall"]
    space_of = {f.id: f.space_id for f in e.surfaces.wall_faces} | {c.id: c.space_id for c in e.surfaces.ceilings}
    surfaces = run.plugin_details["layout"]["surfaces"]
    groups = [(s.name, [x for x in surfaces if space_of[x["id"]] == s.id]) for s in e.building.spaces]
    return page(request, "layout.html", project=p, est=e, run=run, tab="layout",
                groups=[g for g in groups if g[1]], sheet=run.plugin_details["layout"]["sheet"])


def main() -> None:
    import uvicorn

    uvicorn.run("estimator.web.app:app", host="127.0.0.1", port=8000)
