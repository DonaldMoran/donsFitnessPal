"""FastAPI application entry point."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path

from .config import load_config
from .db import get_db, init_db
from .helpers import now_local

config = load_config()
init_db(config.db_path)

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="donsFitnessPal", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# Wire routers (they need templates + config at import time).
from . import (routes_coach, routes_exercise, routes_food, routes_llm,  # noqa: E402
               routes_log, routes_pages, routes_profile, routes_recipes,
               routes_scan)

for mod in (routes_log, routes_pages, routes_food, routes_llm, routes_scan,
            routes_exercise, routes_recipes, routes_profile, routes_coach):
    mod.templates = templates
    mod.config = config
    app.include_router(mod.router)


def _seed_profiles() -> None:
    """Seed profiles only on a fresh database.

    config.yaml is the first-run convenience; after that, profiles are
    managed in the app (create/rename/delete) and must never be touched
    here — a profile the user deletes stays deleted across restarts.
    """
    with get_db(config.db_path) as db:
        n = db.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()["n"]
        if n:
            return
        seeds = [(p.slug, p.name) for p in config.profiles] or [("me", "Me")]
        for slug, name in seeds:
            db.execute("INSERT INTO profiles (slug, name, created_at) "
                       "VALUES (?, ?, ?)", (slug, name, now_local()))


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


@app.exception_handler(RequestValidationError)
async def validation_error_page(request: Request, exc: RequestValidationError):
    """Never show raw JSON for form validation errors (e.g. a 422 when a
    photo or barcode field fails to arrive). Show a friendly page instead."""
    if "text/html" not in request.headers.get("accept", ""):
        return HTMLResponse('{"detail": "validation error"}', status_code=422)
    return HTMLResponse("""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Something went wrong — donsFitnessPal</title>
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100
           min-h-screen flex items-center justify-center p-6">
  <div class="max-w-sm text-center space-y-4">
    <p class="text-4xl">😕</p>
    <h1 class="text-xl font-bold">That didn't go through</h1>
    <p class="text-gray-500 dark:text-gray-400 text-sm">
      The form was missing something — often a photo or barcode that didn't
      make it. Nothing was saved.</p>
    <div class="flex gap-2 justify-center pt-2">
      <button onclick="history.back()"
              class="rounded-lg px-5 py-3 font-semibold bg-emerald-600 text-white">
        Go back &amp; try again</button>
      <a href="/" class="rounded-lg px-5 py-3 text-gray-500 hover:underline">Home</a>
    </div>
  </div>
</body></html>""", status_code=422)