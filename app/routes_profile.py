"""Profile management (create/rename/delete) + settings + weight planner."""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .config import AppConfig
from .db import get_db
from .helpers import (bmi_info, get_goals, get_profile, latest_metric,
                      now_local)
from .projection import (ACTIVITY_LEVELS, HORIZONS, bmr_mifflin, format_date,
                         first_day_reaching, project, suggest_delta, tdee)

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None

DEFAULT_AGE = 40  # used for the estimate when birth year is unknown
MAX_NAME_LEN = 40


def _clean_name(raw: str) -> str:
    """Collapse whitespace and cap length. Empty string if unusable."""
    return " ".join(raw.split())[:MAX_NAME_LEN]


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "profile"


def _unique_slug(db, base: str) -> str:
    slug, n = base, 2
    while db.execute("SELECT 1 FROM profiles WHERE slug = ?",
                     (slug,)).fetchone():
        slug = f"{base}-{n}"
        n += 1
    return slug


@router.post("/_new", response_class=HTMLResponse)
async def create_profile(request: Request, name: str = Form("")):
    """Create a profile from the picker page. Registered before the
    /{slug}/... routes; '_new' can never collide with a real slug."""
    name = _clean_name(name)
    if not name:
        return RedirectResponse("/")
    with get_db(config.db_path) as db:
        slug = _unique_slug(db, _slugify(name))
        db.execute("INSERT INTO profiles (slug, name, created_at) "
                   "VALUES (?, ?, ?)", (slug, name, now_local()))
    return RedirectResponse(f"/p/{slug}")


def _age(birth_year: int | None) -> int:
    if not birth_year:
        return DEFAULT_AGE
    age = datetime.now().year - birth_year
    return age if 10 <= age <= 110 else DEFAULT_AGE


@router.get("/{slug}/settings", response_class=HTMLResponse)
async def settings_page(request: Request, slug: str, toast: str = ""):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        lw = latest_metric(db, profile["id"])
        ctx = {
            "profile": dict(profile),
            "slug": slug,
            "bmi": bmi_info(lw["value"] if lw else None, profile["height_in"]),
            "toast": toast,
            "warning": "",
        }
    return templates.TemplateResponse(request, "settings.html", ctx)


@router.post("/{slug}/settings", response_class=HTMLResponse)
async def save_settings(request: Request, slug: str, name: str = Form(""),
                        sex: str = Form(""), birth_year: str = Form(""),
                        height_ft: str = Form(""), height_in: str = Form("")):
    sex = sex if sex in ("m", "f") else None
    birth_year = int(birth_year) if birth_year.strip().isdigit() else None
    if birth_year is not None and not (1915 <= birth_year <= datetime.now().year):
        birth_year = None
    height = None
    try:
        ft = float(height_ft) if height_ft.strip() else 0.0
        inch = float(height_in) if height_in.strip() else 0.0
        if ft > 0 or inch > 0:
            height = round(ft * 12 + inch, 1)
    except ValueError:
        pass

    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        pid = profile["id"]
        # Rename: display name only — the slug (and bookmarked URL) never
        # changes. A blank name field keeps the current name.
        new_name = _clean_name(name) or profile["name"]
        db.execute("UPDATE profiles SET name = ?, sex = ?, birth_year = ?, "
                   "height_in = ? WHERE id = ?",
                   (new_name, sex, birth_year, height, pid))
    return await settings_page(request, slug, toast="Settings saved")


@router.post("/{slug}/delete", response_class=HTMLResponse)
async def delete_profile(request: Request, slug: str):
    """Delete a profile; ON DELETE CASCADE removes all their data.
    Guardrail: the last remaining profile can't be deleted."""
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return RedirectResponse("/")
        n = db.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()["n"]
        if n <= 1:
            return await settings_page(
                request, slug, toast="Keep at least one profile")
        db.execute("DELETE FROM profiles WHERE id = ?", (profile["id"],))
    return RedirectResponse("/")


@router.get("/{slug}/plan", response_class=HTMLResponse)
async def plan_page(request: Request, slug: str):
    return _plan(request, slug)


@router.post("/{slug}/plan", response_class=HTMLResponse)
async def run_plan(request: Request, slug: str,
                   activity: float = Form(1.375),
                   target_lb: str = Form(""), horizon: int = Form(90)):
    target = None
    try:
        t = float(target_lb)
        if 50 <= t <= 600:
            target = t
    except ValueError:
        pass
    if horizon not in [d for d, _ in HORIZONS]:
        horizon = 90
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        goals = get_goals(db, pid)
    if target is None:
        target = goals.get("weight_target_lb")
    return _plan(request, slug, activity=activity, target=target,
                       horizon=horizon)


def _plan(request: Request, slug: str, activity: float = 1.375,
          target: float | None = None, horizon: int = 90):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        lw = latest_metric(db, profile["id"])
        goals = get_goals(db, profile["id"])

    weight = round(lw["value"], 1) if lw else None
    height = profile["height_in"]
    age = _age(profile["birth_year"])
    sex = profile["sex"]

    # When a daily calorie goal is set, the plan projects at that intake
    # instead of suggesting an aggressive deficit. 1,200 Cal stays as the
    # safety floor even then.
    goal_kcal = goals.get("calorie_target")
    planned_intake = max(float(goal_kcal), 1200.0) if goal_kcal else None
    goal_clamped = bool(goal_kcal and goal_kcal < 1200.0)

    plan = None
    if weight:
        if target is None:
            target = goals.get("weight_target_lb")
        tdee_kcal = tdee(sex, weight, height, age, activity)
        losing = target is not None and target < weight
        rows = []
        for days, label in HORIZONS:
            if target is None:
                rows.append({"label": label, "days": days})
                continue
            if planned_intake is not None:
                intake = planned_intake
                series = project(weight, tdee_kcal, tdee_kcal - intake, days)
                reached = first_day_reaching(series, target, losing)
                row = {
                    "label": label, "days": days,
                    "intake": round(intake),
                    "end_weight": round(series[-1][1], 1),
                    "reached": reached is not None,
                    "date": format_date(reached) if reached is not None else None,
                }
                if reached is None:
                    # Secondary info: the fastest safe pace that would make
                    # the target within this horizon, if it beats the goal.
                    _, sug_intake = suggest_delta(weight, tdee_kcal, target, days)
                    sug = max(sug_intake, 1200.0)
                    if sug < intake:
                        s_series = project(weight, tdee_kcal, tdee_kcal - sug,
                                           days)
                        s_reached = first_day_reaching(s_series, target, losing)
                        if s_reached is not None:
                            row["faster"] = {"intake": round(sug),
                                             "date": format_date(s_reached)}
                rows.append(row)
            else:
                delta, intake = suggest_delta(weight, tdee_kcal, target, days)
                intake = max(intake, 1200.0)  # honest floor; date may slip
                series = project(weight, tdee_kcal, tdee_kcal - intake, days)
                reached = first_day_reaching(series, target, losing)
                rows.append({
                    "label": label, "days": days,
                    "intake": round(intake),
                    "end_weight": round(series[-1][1], 1),
                    "reached": reached is not None,
                    "date": format_date(reached) if reached is not None else None,
                })
        # Chart series for the chosen horizon at its planned intake.
        row = next((r for r in rows if r["days"] == horizon), None)
        chart = None
        if row and target is not None:
            series = project(weight, tdee_kcal, tdee_kcal - row["intake"],
                             horizon)
            chart = {"labels": [format_date(d) for d, _ in series],
                     "weights": [round(w, 1) for _, w in series]}
        plan = {"tdee": round(tdee_kcal), "bmr": round(bmr_mifflin(sex, weight, height, age)),
                "rows": rows, "chart": chart}

    ctx = {
        "profile": dict(profile),
        "slug": slug,
        "weight_lb": weight,
        "height_in": height,
        "age": age,
        "activity": activity,
        "target": target,
        "horizon": horizon,
        "activity_levels": ACTIVITY_LEVELS,
        "horizons": HORIZONS,
        "goal_kcal": goal_kcal,
        "goal_clamped": goal_clamped,
        "plan": plan,
        "toast": "",
        "warning": "",
    }
    return templates.TemplateResponse(request, "plan.html", ctx)
