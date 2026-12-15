"""Page routes: dashboard, goals, progress + chart-data JSON."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import AppConfig
from .db import get_db
from .helpers import (MEALS, bmi_info, custom_foods, day_entries,
                      day_exercise_kcal, day_totals, get_goals, get_profile,
                      latest_metric, macro_targets, water_total_oz)
from .units import default_meal_for_hour

router = APIRouter(prefix="/p")

templates = None
config: AppConfig = None


def parse_view_date(raw: str):
    """Validate a YYYY-MM-DD query/form value; return it or None."""
    try:
        datetime.strptime(raw, "%Y-%m-%d")
        return raw
    except (ValueError, TypeError):
        return None


def _dashboard_ctx(db, profile, slug: str, date: str = "") -> dict:
    pid = profile["id"]
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    view_date = parse_view_date(date) or today
    is_today = view_date == today
    lw = latest_metric(db, pid)
    weight = lw["value"] if lw else None
    goals = get_goals(db, pid)
    d = datetime.strptime(view_date, "%Y-%m-%d")
    return {
        "profile": dict(profile),
        "slug": slug,
        "today": today,
        "tomorrow": (now + timedelta(days=1)).strftime("%Y-%m-%d"),
        "view_date": view_date,
        "is_today": is_today,
        "prev_date": (d - timedelta(days=1)).strftime("%Y-%m-%d"),
        "next_date": (d + timedelta(days=1)).strftime("%Y-%m-%d"),
        "all_profiles": [dict(r) for r in db.execute(
            "SELECT id, slug, name FROM profiles ORDER BY name")],
        "totals": day_totals(db, pid, view_date),
        "entries": day_entries(db, pid, view_date),
        "meals": MEALS,
        "goals": goals,
        "macro_targets": macro_targets(goals),
        "water_oz": round(water_total_oz(db, pid, view_date), 1),
        "latest_weight": dict(lw) if lw else None,
        "exercise_kcal": round(day_exercise_kcal(db, pid, view_date)),
        "bmi": bmi_info(weight, profile["height_in"]),
        "foods": custom_foods(db, pid),
        "default_meal": default_meal_for_hour(now.hour) if is_today else "breakfast",
        "toast": "",
        "warning": "",
        "undo_id": None,
        "undo_ids": None,
        "undo_target": "",
    }


@router.get("/{slug}", response_class=HTMLResponse)
async def dashboard(request: Request, slug: str, date: str = ""):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = _dashboard_ctx(db, profile, slug, date=date)
    return templates.TemplateResponse(request, "profile.html", ctx)


@router.get("/{slug}/goals", response_class=HTMLResponse)
async def goals_page(request: Request, slug: str):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = {"profile": dict(profile), "slug": slug,
               "goals": get_goals(db, profile["id"]), "toast": "", "warning": ""}
    return templates.TemplateResponse(request, "goals.html", ctx)


@router.post("/{slug}/goals", response_class=HTMLResponse)
async def save_goals(request: Request, slug: str,
                     calorie_target: float = Form(0),
                     protein_pct: float = Form(0),
                     carbs_pct: float = Form(0),
                     fat_pct: float = Form(0),
                     water_oz: float = Form(0),
                     weight_target_lb: float = Form(0)):
    def num(v):
        return v if v and v > 0 else None
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        db.execute(
            """INSERT INTO goals (profile_id, calorie_target, protein_pct,
                   carbs_pct, fat_pct, water_oz, weight_target_lb, updated_at)
               VALUES (?,?,?,?,?,?,?, datetime('now', 'localtime'))
               ON CONFLICT(profile_id) DO UPDATE SET
                 calorie_target=excluded.calorie_target,
                 protein_pct=excluded.protein_pct,
                 carbs_pct=excluded.carbs_pct,
                 fat_pct=excluded.fat_pct,
                 water_oz=excluded.water_oz,
                 weight_target_lb=excluded.weight_target_lb,
                 updated_at=datetime('now', 'localtime')""",
            (pid, num(calorie_target), num(protein_pct), num(carbs_pct),
             num(fat_pct), num(water_oz), num(weight_target_lb)))
    return await goals_page(request, slug)


@router.get("/{slug}/progress", response_class=HTMLResponse)
async def progress_page(request: Request, slug: str):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = {"profile": dict(profile), "slug": slug,
               "goals": get_goals(db, profile["id"])}
    return templates.TemplateResponse(request, "progress.html", ctx)


def _series(db, pid: int, days: int, kind: str):
    start = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    if kind == "weight":
        rows = db.execute(
            """SELECT measured_on d, AVG(value) v FROM body_metrics
               WHERE profile_id = ? AND kind='weight' AND deleted_at IS NULL
                 AND measured_on >= ? GROUP BY measured_on ORDER BY d""",
            (pid, start)).fetchall()
    elif kind == "calories":
        rows = db.execute(
            """SELECT date(logged_at) d, SUM(kcal) v FROM entries
               WHERE profile_id = ? AND deleted_at IS NULL AND date(logged_at) >= ?
               GROUP BY d ORDER BY d""", (pid, start)).fetchall()
    else:  # macros
        rows = db.execute(
            """SELECT date(logged_at) d, SUM(protein_g) p, SUM(carbs_g) c,
                      SUM(fat_g) f FROM entries
               WHERE profile_id = ? AND deleted_at IS NULL AND date(logged_at) >= ?
               GROUP BY d ORDER BY d""", (pid, start)).fetchall()
        return [{"date": r["d"], "protein": round(r["p"] or 0, 1),
                 "carbs": round(r["c"] or 0, 1), "fat": round(r["f"] or 0, 1)}
                for r in rows]
    return [{"date": r["d"], "value": round(r["v"], 1)} for r in rows]


@router.get("/{slug}/data/{kind}.json")
async def chart_data(request: Request, slug: str, kind: str, days: int = 90):
    if kind not in ("weight", "calories", "macros"):
        return JSONResponse({"error": "unknown kind"}, status_code=404)
    days = max(1, min(days, 3650))
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return JSONResponse({"error": "no profile"}, status_code=404)
        data = _series(db, profile["id"], days, kind)
    return JSONResponse(data)