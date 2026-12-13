"""Mutation routes: log/delete entries, water, weight."""
from __future__ import annotations

import sqlite3
from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .helpers import MEALS, MAX_ENTRY_GRAMS, MAX_ENTRY_KCAL, get_profile
from .units import to_grams

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None


def _dashboard(request: Request, slug: str, toast: str = "",
               warning: str = "", undo_id: int | None = None,
               status_code: int = 200):
    from .routes_pages import _dashboard_ctx
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = _dashboard_ctx(db, profile, slug)
        ctx["toast"] = toast
        ctx["warning"] = warning
        ctx["undo_id"] = undo_id
    return templates.TemplateResponse(request, "profile.html", ctx,
                                      status_code=status_code)


@router.post("/{slug}/entry", response_class=HTMLResponse)
async def add_entry(request: Request, slug: str,
                    meal: str = Form(...),
                    kind: str = Form("custom"),
                    food_id: int = Form(0),
                    qty: str | None = Form(None),  # lenient: blank/garbage -> 0
                    unit: str = Form("g"),
                    # new-food fields (used when food_id == 0). Numbers are
                    # strings because blank optional inputs submit as "".
                    new_name: str = Form(""),
                    new_kcal: str = Form(""),
                    new_protein: str = Form(""),
                    new_carbs: str = Form(""),
                    new_fat: str = Form(""),
                    new_serving_g: str = Form(""),
                    confirm: int = Form(0)):
    """Log one serving of a searched food, or an ad-hoc new food.

    kind selects where food_id lives: 'usda' -> usda_foods (fdc_id),
    anything else -> the profile's foods table. unit='serving' uses the
    food's own serving size instead of qty*unit.
    """
    if meal not in MEALS:
        meal = "snack"

    def _num(raw) -> float:
        """Lenient parse: blank/garbage optional numeric inputs -> 0."""
        try:
            return float(str(raw or "").strip())
        except ValueError:
            return 0.0

    qty_n = _num(qty)

    def _weight_label() -> tuple[float, str] | None:
        """grams + display label for qty/unit, or None on bad unit."""
        try:
            grams = round(to_grams(qty_n, unit), 1)
        except ValueError:
            return None
        if grams <= 0:
            return None
        label = f"{qty_n:g} {unit}" if unit != "g" else f"{qty_n:g} g"
        return grams, label

    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        pid = profile["id"]

        food_id_col, usda_fdc_id = (food_id, None)

        if food_id:
            from .food_search import get_by_id
            food = get_by_id(db, kind, food_id)
            if food is None:
                return _dashboard(request, slug, warning="Food not found.")
            if unit == "serving":
                grams = food.get("serving_grams") or 100.0
                label = food.get("serving_label") or f"{grams:g} g"
            else:
                resolved = _weight_label()
                if resolved is None:
                    return _dashboard(
                        request, slug,
                        warning=(f"Unknown unit '{unit}'."
                                 if unit not in ("g", "oz", "lb", "kg")
                                 else "Quantity must be positive."))
                grams, label = resolved
            factor = grams / 100.0
            kcal = (food["kcal_per_100g"] or 0) * factor
            protein = (food["protein_g_per_100g"] or 0) * factor
            carbs = (food["carbs_g_per_100g"] or 0) * factor
            fat = (food["fat_g_per_100g"] or 0) * factor
            name = food["name"]
            if kind == "usda":
                # USDA rows have no foods.id — snapshot the fdc id instead.
                food_id_col, usda_fdc_id = None, food_id
        else:
            # Create an ad-hoc custom food from the inline form.
            new_kcal = _num(new_kcal)
            new_protein = _num(new_protein)
            new_carbs = _num(new_carbs)
            new_fat = _num(new_fat)
            new_serving_g = _num(new_serving_g)
            if not new_name.strip():
                return _dashboard(request, slug,
                                  warning="Pick a food or give the new one a name.")
            if new_serving_g <= 0 and new_kcal <= 0:
                return _dashboard(request, slug, warning="Add calories for the new food.")
            if unit == "serving":
                if new_serving_g <= 0:
                    return _dashboard(request, slug,
                                      warning="Add a serving size (g) for the new food.")
                grams = new_serving_g
                label = "1 serving"
            else:
                resolved = _weight_label()
                if resolved is None:
                    return _dashboard(
                        request, slug,
                        warning=(f"Unknown unit '{unit}'."
                                 if unit not in ("g", "oz", "lb", "kg")
                                 else "Quantity must be positive."))
                grams, label = resolved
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
            food_id_col = cur.lastrowid

        # ---- Plausibility guardrail: warn, never block ----
        suspicious = kcal > MAX_ENTRY_KCAL or grams > MAX_ENTRY_GRAMS
        if suspicious and not confirm:
            return _confirm_page(
                request, slug, meal=meal, kind=kind, food_id=food_id,
                qty=qty or "", unit=unit,
                new_name=new_name, new_kcal=new_kcal, new_protein=new_protein,
                new_carbs=new_carbs, new_fat=new_fat,
                new_serving_g=new_serving_g, kcal=kcal, grams=grams, name=name)

        db.execute(
            """INSERT INTO entries (profile_id, meal, food_id, usda_fdc_id,
                   name_snapshot, grams, kcal, protein_g, carbs_g, fat_g)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (pid, meal, food_id_col, usda_fdc_id, name, grams, round(kcal, 1),
             round(protein, 1), round(carbs, 1), round(fat, 1)))
    return _dashboard(request, slug, toast=f"Logged {name} ({label})")


def _confirm_page(request: Request, slug: str, **kw):
    """Interstitial 'log it anyway?' page for suspicious entries."""
    from html import escape
    hidden = "".join(
        f'<input type="hidden" name="{k}" value="{escape(str(v), quote=True)}">'
        for k, v in kw.items() if k not in ("kcal", "grams", "name"))
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 min-h-screen flex items-center justify-center p-4">
<div class="max-w-md w-full bg-white rounded-xl shadow p-6 space-y-4">
  <h1 class="text-xl font-bold">Double-check this?</h1>
  <p class="text-gray-600">{kw['kcal']:,.0f} Calories ({kw['grams']:g} g) of
     <b>{escape(str(kw['name']))}</b> is a lot for one entry.</p>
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