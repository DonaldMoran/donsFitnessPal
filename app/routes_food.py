"""Food search autocomplete + quick logging from search results."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import AppConfig
from .db import get_db
from .food_search import search
from .helpers import get_profile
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
                    qty: float = Form(1), unit: str = Form("serving")):
    """Log a food picked from search. unit='serving' uses serving_grams."""
    from .routes_log import _dashboard
    from .helpers import MEALS
    if meal not in MEALS:
        meal = "snack"
    try:
        from .food_search import get_by_id
        with get_db(config.db_path) as db:
            food = get_by_id(db, kind, food_id)
            if food is None:
                return _dashboard(request, slug, warning="Food not found.")
            if unit == "serving":
                grams = food.get("serving_grams") or 100.0
                label = food.get("serving_label") or f"{grams:g} g"
            else:
                grams = round(to_grams(qty, unit), 1)
                label = f"{qty:g} {unit}"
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
                       carbs_g, fat_g)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (get_profile(db, slug)["id"], meal, food_id_col, usda_fdc_id,
                 recipe_id, name, grams, round(kcal, 1), round(protein, 1),
                 round(carbs, 1), round(fat, 1)))
    except ValueError:
        return _dashboard(request, slug, warning=f"Unknown unit '{unit}'.")
    return _dashboard(request, slug, toast=f"Logged {name} ({label})")
