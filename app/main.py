"""FastAPI application entry point."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path

from .config import load_config
from .db import get_db, init_db

config = load_config()
init_db(config.db_path)

app = FastAPI(title="donsFitnessPal", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"),
          name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# Wire routers (they need templates + config at import time).
from . import routes_log, routes_pages  # noqa: E402

routes_log.templates = templates
routes_log.config = config
routes_pages.templates = templates
routes_pages.config = config
app.include_router(routes_log.router)
app.include_router(routes_pages.router)


def _seed_profiles() -> None:
    with get_db(config.db_path) as db:
        known = {r["slug"] for r in
                 db.execute("SELECT slug FROM profiles").fetchall()}
        for p in config.profiles:
            if p.slug not in known:
                db.execute("INSERT INTO profiles (slug, name) VALUES (?, ?)",
                           (p.slug, p.name))


def _profiles() -> list[dict]:
    _seed_profiles()
    with get_db(config.db_path) as db:
        rows = db.execute("SELECT id, slug, name FROM profiles ORDER BY id").fetchall()
    return [dict(r) for r in rows]


_seed_profiles()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    profiles = _profiles()
    if len(profiles) == 1:
        return RedirectResponse(f"/p/{profiles[0]['slug']}")
    return templates.TemplateResponse(request, "index.html",
                                      {"profiles": profiles})


@app.get("/health")
async def health():
    return {"status": "ok", "app": "donsFitnessPal"}