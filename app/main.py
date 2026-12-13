"""FastAPI application entry point."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path

from .config import load_config, PROJECT_ROOT
from .db import get_db, init_db

config = load_config()
init_db(config.db_path)

app = FastAPI(title="donsFitnessPal", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"),
          name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def _profiles() -> list[dict]:
    with get_db(config.db_path) as db:
        rows = db.execute("SELECT id, slug, name FROM profiles ORDER BY id").fetchall()
    known = {r["slug"] for r in rows}
    # Seed any profiles from config that don't exist yet.
    with get_db(config.db_path) as db:
        for p in config.profiles:
            if p.slug not in known:
                db.execute("INSERT INTO profiles (slug, name) VALUES (?, ?)",
                           (p.slug, p.name))
    with get_db(config.db_path) as db:
        rows = db.execute("SELECT id, slug, name FROM profiles ORDER BY id").fetchall()
    return [dict(r) for r in rows]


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


@app.get("/p/{slug}", response_class=HTMLResponse)
async def profile_page(request: Request, slug: str):
    profiles = _profiles()
    profile = next((p for p in profiles if p["slug"] == slug), None)
    if profile is None:
        return templates.TemplateResponse(
            request, "index.html", {"profiles": profiles}, status_code=404)
    return templates.TemplateResponse(request, "profile.html", {"profile": profile})