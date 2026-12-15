"""Exercise logging: MET-based calorie estimate, log/delete with undo."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .exercise_mets import EXERCISE_METS, MET_BY_NAME, exercise_kcal
from .helpers import (day_exercises, day_exercise_kcal, get_profile,
                      latest_metric, now_local)

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None

DEFAULT_WEIGHT_LB = 170.0  # used for the kcal estimate when no weight logged


def _page(request: Request, slug: str, toast: str = "", warning: str = "",
          status_code: int = 200):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        pid = profile["id"]
        today = datetime.now().strftime("%Y-%m-%d")
        lw = latest_metric(db, pid)
        exercises = day_exercises(db, pid, today)
        ctx = {
            "profile": dict(profile),
            "slug": slug,
            "exercises": exercises,
            "exercise_kcal": round(day_exercise_kcal(db, pid, today)),
            "weight_lb": round(lw["value"], 1) if lw else None,
            "est_weight_lb": round(lw["value"], 1) if lw else DEFAULT_WEIGHT_LB,
            "mets": [{"name": n, "met": m} for n, m in EXERCISE_METS],
            "toast": toast,
            "warning": warning,
        }
    return templates.TemplateResponse(request, "exercise.html", ctx,
                                      status_code=status_code)


@router.get("/{slug}/exercise", response_class=HTMLResponse)
async def exercise_page(request: Request, slug: str):
    return _page(request, slug)


@router.post("/{slug}/exercise", response_class=HTMLResponse)
async def add_exercise(request: Request, slug: str,
                       name: str = Form(...),
                       minutes: float = Form(...),
                       kcal: float = Form(0)):
    if minutes <= 0 or minutes > 600:
        return _page(request, slug, warning="Minutes must be between 0 and 600.")
    name = name.strip()
    if not name:
        return _page(request, slug, warning="Pick an exercise.")

    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        if kcal <= 0:
            # Estimate from the MET table using the latest known weight.
            met = MET_BY_NAME.get(name)
            lw = latest_metric(db, pid)
            weight = lw["value"] if lw else DEFAULT_WEIGHT_LB
            kcal = exercise_kcal(met, weight, minutes) if met else 0
        if kcal <= 0 or kcal > 5000:
            return _page(request, slug,
                               warning="That calorie estimate doesn't look right — "
                                       "enter it manually.")
        db.execute("INSERT INTO exercises (profile_id, name, minutes, kcal, "
                   "logged_at) VALUES (?, ?, ?, ?, ?)",
                   (pid, name, minutes, round(kcal), now_local()))
    return _page(request, slug, toast=f"Logged {name} ({minutes:g} min)")


@router.post("/{slug}/exercise/{ex_id}/delete", response_class=HTMLResponse)
async def delete_exercise(request: Request, slug: str, ex_id: int):
    with get_db(config.db_path) as db:
        row = db.execute(
            "SELECT name FROM exercises WHERE id = ? AND profile_id = "
            "(SELECT id FROM profiles WHERE slug = ?)",
            (ex_id, slug)).fetchone()
        if row is None:
            return _page(request, slug, status_code=404)
        name = row["name"]
        db.execute("UPDATE exercises SET deleted_at = "
                   "datetime('now', 'localtime') WHERE id = ?", (ex_id,))
    return _page(request, slug, toast=f"Deleted {name}")