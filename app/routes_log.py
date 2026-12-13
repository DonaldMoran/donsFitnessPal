"""Mutation routes: log/delete entries, water, weight."""
from __future__ import annotations

import sqlite3
from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .helpers import (MEALS, MAX_ENTRY_GRAMS, MAX_ENTRY_KCAL, custom_foods,
                      get_profile)
from .units import default_meal_for_hour, to_grams

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None


def _dashboard(request: Request, slug: str, toast: str = "",
               warning: str = "", undo_id: int | None = None,
               status_code: int = 200):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        pid = profile["id"]
        today = datetime.now().strftime("%Y-%m-%d")
        from .helpers import (day_entries, day_totals, get_goals,
                              latest_metric, water_total_oz)
        ctx = {
            "profile": dict(profile),
            "slug": slug,
            "today": today,
            "totals": day_totals(db, pid, today),
            "entries": day_entries(db, pid, today),
            "meals": MEALS,
            "goals": get_goals(db, pid),
            "water_oz": round(water_total_oz(db, pid, today), 1),
            "latest_weight": dict(latest_metric(db, pid)) if latest_metric(db, pid) else None,
            "foods": custom_foods(db, pid),
            "default_meal": default_meal_for_hour(datetime.now().hour),
            "toast": toast,
            "warning": warning,
            "undo_id": undo_id,
        }
    return templates.TemplateResponse(request, "profile.html", ctx,
                                      status_code=status_code)


@router.post("/{slug}/entry", response_class=HTMLResponse)
async def add_entry(request: Request, slug: str,
                    meal: str = Form(...),
                    food_id: int = Form(0),
                    qty: float = Form(...),
                    unit: str = Form("g"),
                    # new-food fields (used when food_id == 0)
                    new_name: str = Form(""),
                    new_kcal: float = Form(0),
                    new_protein: float = Form(0),
                    new_carbs: float = Form(0),
                    new_fat: float = Form(0),
                    new_serving_g: float = Form(0),
                    confirm: int = Form(0)):
    if meal not in MEALS:
        meal = "snack"
    try:
        grams = round(to_grams(qty, unit), 1)
    except ValueError:
        return _dashboard(request, slug, warning=f"Unknown unit '{unit}'.")
    if grams <= 0:
        return _dashboard(request, slug, warning="Quantity must be positive.")

    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        pid = profile["id"]

        if food_id:
            food = db.execute("SELECT * FROM foods WHERE id = ?",
                              (food_id,)).fetchone()
            if food is None:
                return _dashboard(request, slug, warning="Food not found.")
            f = dict(food)
            factor = grams / 100.0
            kcal = (f["kcal_per_100g"] or 0) * factor
            protein = (f["protein_g_per_100g"] or 0) * factor
            carbs = (f["carbs_g_per_100g"] or 0) * factor
            fat = (f["fat_g_per_100g"] or 0) * factor
            name = f["name"]
        else:
            # Create an ad-hoc custom food from the inline form.
            if not new_name.strip():
                return _dashboard(request, slug,
                                  warning="Pick a food or give the new one a name.")
            if new_serving_g <= 0 and new_kcal <= 0:
                return _dashboard(request, slug, warning="Add calories for the new food.")
            serving_g = new_serving_g if new_serving_g > 0 else grams
            per100 = 100.0 / serving_g
            kcal = new_kcal * (grams / serving_g)
            protein = new_protein * (grams / serving_g)
            carbs = new_carbs * (grams / serving_g)
            fat = new_fat * (grams / serving_g)
            name = new_name.strip()
            cur = db.execute(
                """INSERT INTO foods (profile_id, name, source,
                       kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                       fat_g_per_100g, serving_grams)
                   VALUES (?, ?, 'custom', ?, ?, ?, ?, ?)""",
                (pid, name, new_kcal * per100, new_protein * per100,
                 new_carbs * per100, new_fat * per100, serving_g))
            food_id = cur.lastrowid

        # ---- Plausibility guardrail: warn, never block ----
        suspicious = kcal > MAX_ENTRY_KCAL or grams > MAX_ENTRY_GRAMS
        if suspicious and not confirm:
            return _confirm_page(
                request, slug, meal=meal, food_id=food_id, qty=qty, unit=unit,
                new_name=new_name, new_kcal=new_kcal, new_protein=new_protein,
                new_carbs=new_carbs, new_fat=new_fat,
                new_serving_g=new_serving_g, kcal=kcal, grams=grams, name=name)

        db.execute(
            """INSERT INTO entries (profile_id, meal, food_id, name_snapshot,
                   grams, kcal, protein_g, carbs_g, fat_g)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, meal, food_id, name, grams, round(kcal, 1),
             round(protein, 1), round(carbs, 1), round(fat, 1)))
    label = f"{qty:g} {unit}" if unit != "g" else f"{qty:g} g"
    return _dashboard(request, slug, toast=f"Logged {name} ({label})")


def _confirm_page(request: Request, slug: str, **kw):
    """Interstitial 'log it anyway?' page for suspicious entries."""
    hidden = "".join(
        f'<input type="hidden" name="{k}" value="{v}">'
        for k, v in kw.items() if k not in ("kcal", "grams", "name"))
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 min-h-screen flex items-center justify-center p-4">
<div class="max-w-md w-full bg-white rounded-xl shadow p-6 space-y-4">
  <h1 class="text-xl font-bold">Double-check this?</h1>
  <p class="text-gray-600">{kw['kcal']:,.0f} Calories ({kw['grams']:g} g) of
     <b>{kw['name']}</b> is a lot for one entry.</p>
  <form method="post" action="/p/{slug}/entry" class="space-y-3">{hidden}
    <input type="hidden" name="confirm" value="1">
    <button class="w-full bg-accent text-white rounded-lg py-3 font-semibold">
      Yes, log it</button>
  </form>
  <a href="/p/{slug}" class="block text-center text-gray-500 hover:underline">
    No, take me back</a>
</div></body></html>"""
    return HTMLResponse(html)


@router.post("/{slug}/entry/{entry_id}/delete", response_class=HTMLResponse)
async def delete_entry(request: Request, slug: str, entry_id: int):
    with get_db(config.db_path) as db:
        row = db.execute(
            "SELECT name_snapshot FROM entries WHERE id = ? AND profile_id = "
            "(SELECT id FROM profiles WHERE slug = ?)",
            (entry_id, slug)).fetchone()
        if row is None:
            return _dashboard(request, slug, status_code=404)
        name = row["name_snapshot"]
        db.execute("UPDATE entries SET deleted_at = datetime('now') WHERE id = ?",
                   (entry_id,))
    return _dashboard(request, slug, toast=f"Deleted {name}", undo_id=entry_id)


@router.post("/{slug}/entry/{entry_id}/restore", response_class=HTMLResponse)
async def restore_entry(request: Request, slug: str, entry_id: int):
    with get_db(config.db_path) as db:
        db.execute("""UPDATE entries SET deleted_at = NULL WHERE id = ? AND
                      profile_id = (SELECT id FROM profiles WHERE slug = ?)""",
                   (entry_id, slug))
    return _dashboard(request, slug, toast="Restored")


@router.post("/{slug}/water", response_class=HTMLResponse)
async def add_water(request: Request, slug: str, ounces: float = Form(...)):
    if ounces <= 0:
        return _dashboard(request, slug, warning="Enter a positive amount.")
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        db.execute("INSERT INTO water_logs (profile_id, ounces) VALUES (?, ?)",
                   (pid, ounces))
    return _dashboard(request, slug, toast=f"+{ounces:g} oz water")


@router.post("/{slug}/water/undo", response_class=HTMLResponse)
async def undo_water(request: Request, slug: str):
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        row = db.execute(
            """SELECT id FROM water_logs WHERE profile_id = ? AND deleted_at IS NULL
               ORDER BY logged_at DESC, id DESC LIMIT 1""", (pid,)).fetchone()
        if row:
            db.execute("UPDATE water_logs SET deleted_at = datetime('now') WHERE id = ?",
                       (row["id"],))
    return _dashboard(request, slug, toast="Removed last water entry")


@router.post("/{slug}/weight", response_class=HTMLResponse)
async def add_weight(request: Request, slug: str, value: float = Form(...)):
    if value <= 0 or value > 1500:
        return _dashboard(request, slug, warning="That weight doesn't look right — check the number.")
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        today = datetime.now().strftime("%Y-%m-%d")
        db.execute(
            """INSERT INTO body_metrics (profile_id, kind, value, measured_on)
               VALUES (?, 'weight', ?, ?)""", (pid, value, today))
    return _dashboard(request, slug, toast=f"Weight logged: {value:g} lb")