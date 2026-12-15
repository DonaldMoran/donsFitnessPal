"""Food search autocomplete + quick logging from search results."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import AppConfig
from .db import get_db
from .food_search import search
from .helpers import get_profile, now_local
from .units import to_grams

router = APIRouter(prefix="/p")

templates = None
config: AppConfig = None


@router.get("/{slug}/search")
async def food_search(request: Request, slug: str, q: str = ""):
    if len(q.strip()) < 2:
        return JSONResponse([])
    with get_db(config.db_path) as db:
        results = search(db, q, limit=12)
    return JSONResponse(results)


@router.post("/{slug}/quick-log", response_class=HTMLResponse)
async def quick_log(request: Request, slug: str,
                    kind: str = Form(...), food_id: int = Form(...),
                    meal: str = Form("snack"),
                    qty: str = Form("1"), unit: str = Form("serving"),
                    date: str = Form("")):
    """Log a food picked from search.

    unit='serving' treats qty as the number of servings (fractions
    allowed); weight units convert qty directly to grams. date stamps
    the entry onto the day the user is viewing (blank -> today).
    """
    from .routes_log import _dashboard, _resolve_date, _stamp
    from .helpers import MEALS, servings_label
    if meal not in MEALS:
        meal = "snack"
    view_date = _resolve_date(date)
    try:
        qty_n = float(str(qty).strip())
    except ValueError:
        qty_n = 0.0
    try:
        from .food_search import get_by_id
        with get_db(config.db_path) as db:
            food = get_by_id(db, kind, food_id)
            if food is None:
                return _dashboard(request, slug, warning="Food not found.",
                                  date=date)
            if unit == "serving":
                per = food.get("serving_grams") or 100.0
                n = qty_n if qty_n > 0 else 1.0
                grams = per if n == 1 else round(per * n, 1)
                label = ((food.get("serving_label") or f"{grams:g} g")
                         if n == 1 else servings_label(n))
            else:
                grams = round(to_grams(qty_n, unit), 1)
                label = f"{qty_n:g} {unit}"
            factor = grams / 100.0
            kcal = (food["kcal_per_100g"] or 0) * factor
            protein = (food["protein_g_per_100g"] or 0) * factor
            carbs = (food["carbs_g_per_100g"] or 0) * factor
            fat = (food["fat_g_per_100g"] or 0) * factor
            name = food["name"]
            # Attach to an existing foods row when possible; USDA rows have
            # no foods.id so we snapshot only, and recipes link via recipe_id.
            food_id_col = food_id if kind not in ("usda", "recipe") else None
            usda_fdc_id = food_id if kind == "usda" else None
            recipe_id = food_id if kind == "recipe" else None
            db.execute(
                """INSERT INTO entries (profile_id, meal, food_id, usda_fdc_id,
                       recipe_id, name_snapshot, grams, kcal, protein_g,
                       carbs_g, fat_g, logged_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (get_profile(db, slug)["id"], meal, food_id_col, usda_fdc_id,
                 recipe_id, name, grams, round(kcal, 1), round(protein, 1),
                 round(carbs, 1), round(fat, 1), _stamp(view_date)))
    except ValueError:
        return _dashboard(request, slug, date=date,
                          warning=f"Unknown unit '{unit}'.")
    msg = f"Logged {name} ({label})"
    if view_date != now_local()[:10]:
        d = datetime.strptime(view_date, "%Y-%m-%d")
        msg += f" for {d:%b} {d.day}"
    return _dashboard(request, slug, toast=msg, date=date)
