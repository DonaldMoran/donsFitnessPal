"""FastAPI application entry point."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path

from .config import load_config
from .db import get_db, init_db

config = load_config()
init_db(config.db_path)

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="donsFitnessPal", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# Wire routers (they need templates + config at import time).
from . import (routes_exercise, routes_food, routes_llm, routes_log,  # noqa: E402
               routes_pages, routes_profile, routes_recipes, routes_scan)

for mod in (routes_log, routes_pages, routes_food, routes_llm, routes_scan,
            routes_exercise, routes_recipes, routes_profile):
    mod.templates = templates
    mod.config = config
    app.include_router(mod.router)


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


# ---- PWA assets served from root paths (service worker scope + manifest MIME) ----

@app.get("/manifest.webmanifest")
async def manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest",
                        media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker():
    return FileResponse(STATIC_DIR / "sw.js",
                        media_type="application/javascript")


@app.get("/offline", response_class=HTMLResponse)
async def offline(request: Request):
    return templates.TemplateResponse(request, "offline.html", {})