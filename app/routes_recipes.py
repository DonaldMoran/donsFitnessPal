"""Recipes: build a named batch from searched foods, log one serving."""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import AppConfig
from .db import get_db
from .food_search import search
from .helpers import MEALS, get_profile, now_local
from .llm import chat, extract_json
from .routes_llm import _default_grams

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None

RECIPE_PARSE_PROMPT = """You parse recipe ingredient descriptions into structured JSON for a calorie tracker.

Return ONLY a JSON object, no prose:
{"items": [{"query": "<food>", "qty": <number>, "unit": "<unit>"}]}

Rules:
- Split the description into individual ingredients, one item per ingredient.
- query: a simple food name with NO quantities or amounts ("ground beef", not "1 lb ground beef").
- qty: how much the user said; 1 if not stated.
- unit: one of g, oz, lb, cup, tbsp, tsp, ml, piece, slice, serving. Use "serving" if not stated.
- Include oils, butter, and seasonings as their own items when mentioned.
- Never invent nutrition numbers."""


def _recipe_rows(db, pid: int) -> list[dict]:
    """Recipes with per-serving nutrition computed from ingredient snapshots."""
    recipes = db.execute(
        """SELECT id, name, servings, created_at FROM recipes
           WHERE profile_id = ? ORDER BY created_at DESC, id DESC""",
        (pid,)).fetchall()
    out = []
    for r in recipes:
        ing = db.execute(
            """SELECT COALESCE(SUM(grams),0) g,
                      COALESCE(SUM(grams * COALESCE(kcal_per_100g, 0)), 0) / 100.0 kcal,
                      COALESCE(SUM(grams * COALESCE(protein_g_per_100g, 0)), 0) / 100.0 p,
                      COALESCE(SUM(grams * COALESCE(carbs_g_per_100g, 0)), 0) / 100.0 c,
                      COALESCE(SUM(grams * COALESCE(fat_g_per_100g, 0)), 0) / 100.0 f,
                      COUNT(*) n
               FROM recipe_ingredients WHERE recipe_id = ?""",
            (r["id"],)).fetchone()
        s = r["servings"] or 1
        d = dict(r)
        d["ingredients_count"] = ing["n"]
        d["total_grams"] = round(ing["g"])
        d["per_serving"] = {
            "kcal": round(ing["kcal"] / s),
            "protein": round(ing["p"] / s),
            "carbs": round(ing["c"] / s),
            "fat": round(ing["f"] / s),
        }
        out.append(d)
    return out


def _page(request: Request, slug: str, toast: str = "", warning: str = "",
          status_code: int = 200):
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = {
            "profile": dict(profile),
            "slug": slug,
            "recipes": _recipe_rows(db, profile["id"]),
            "meals": MEALS,
            "toast": toast,
            "warning": warning,
        }
    return templates.TemplateResponse(request, "recipes.html", ctx,
                                      status_code=status_code)


@router.get("/{slug}/recipes", response_class=HTMLResponse)
async def recipes_page(request: Request, slug: str):
    return _page(request, slug)


@router.post("/{slug}/recipes/ai-parse")
async def ai_parse_ingredients(request: Request, slug: str,
                               description: str = Form(...)):
    """Parse a free-text recipe description into matched ingredient rows.

    The LLM only extracts names and amounts — every nutrition number comes
    from the local databases via the same search() the meal typeahead uses.
    Returns JSON (not a page re-render) so the builder keeps its in-progress
    state; the client merges rows and dedupes by kind+id.
    """
    description = description.strip()
    if len(description) < 3:
        return JSONResponse({"detail": "Describe the recipe first."},
                            status_code=422)
    try:
        raw = await chat(config.llm, [
            {"role": "system", "content": RECIPE_PARSE_PROMPT},
            {"role": "user", "content": f"Recipe description: {description}"},
        ], json_mode=True)
        data = extract_json(raw)
    except RuntimeError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    except (ValueError, KeyError):
        return JSONResponse(
            {"detail": "Couldn't understand that — try rephrasing."},
            status_code=422)
    if isinstance(data, list):
        data = {"items": data}
    if not isinstance(data, dict) or not data.get("items"):
        return JSONResponse(
            {"detail": "No ingredients found — try naming them."},
            status_code=422)

    items = []
    with get_db(config.db_path) as db:
        for it in data["items"][:12]:
            if not isinstance(it, dict):
                continue
            query = str(it.get("query") or "").strip()
            if not query:
                continue
            try:
                qty = float(it.get("qty") or 1)
            except (TypeError, ValueError):
                qty = 1.0
            unit = str(it.get("unit") or "serving")
            if unit not in ("g", "oz", "lb", "cup", "tbsp", "tsp", "ml",
                            "piece", "slice", "serving"):
                unit = "serving"
            matches = search(db, query, limit=5)
            best = matches[0] if matches else None
            if best is None:
                continue  # unmatched items: user adds them via the search box
            items.append({
                "kind": best["kind"],
                "id": best["id"],
                "name": (f"{best['name']} ({best['brand']})"
                         if best.get("brand") else best["name"]),
                "grams": _default_grams(qty, unit, best),
                "kcal_per_100g": best.get("kcal_per_100g"),
                "protein_g_per_100g": best.get("protein_g_per_100g"),
                "carbs_g_per_100g": best.get("carbs_g_per_100g"),
                "fat_g_per_100g": best.get("fat_g_per_100g"),
            })
    if not items:
        return JSONResponse(
            {"detail": "Couldn't match any foods in that description — "
                       "add them by search instead."},
            status_code=422)
    return {"items": items}


@router.post("/{slug}/recipes", response_class=HTMLResponse)
async def create_recipe(request: Request, slug: str,
                        name: str = Form(...),
                        servings: float = Form(1),
                        ingredients: str = Form("[]")):
    name = name.strip()
    if not name:
        return _page(request, slug, warning="Give the recipe a name.")
    if servings <= 0:
        servings = 1
    try:
        ings = json.loads(ingredients)
        if not isinstance(ings, list) or not ings:
            raise ValueError
    except (ValueError, TypeError):
        return _page(request, slug, warning="Recipe data was malformed — try again.")

    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        cur = db.execute("INSERT INTO recipes (profile_id, name, servings, "
                         "created_at) VALUES (?, ?, ?, ?)",
                         (pid, name, servings, now_local()))
        rid = cur.lastrowid
        for ing in ings:
            try:
                grams = float(ing.get("grams", 0))
                if grams <= 0:
                    continue
                db.execute(
                    """INSERT INTO recipe_ingredients
                           (recipe_id, food_id, usda_fdc_id, name_snapshot, grams,
                            kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                            fat_g_per_100g)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (rid,
                     # 'recipe' kind can't go in food_id either (FK into
                     # foods) — nutrition survives via the snapshot columns.
                     int(ing["id"]) if ing.get("kind") not in ("usda", "recipe") else None,
                     int(ing["id"]) if ing.get("kind") == "usda" else None,
                     str(ing.get("name", "?"))[:200], grams,
                     ing.get("kcal_per_100g"), ing.get("protein_g_per_100g"),
                     ing.get("carbs_g_per_100g"), ing.get("fat_g_per_100g")))
            except (KeyError, ValueError, TypeError):
                continue  # skip malformed rows rather than lose the recipe
    return _page(request, slug, toast=f"Saved recipe “{name}”")


@router.post("/{slug}/recipes/{rid}/delete", response_class=HTMLResponse)
async def delete_recipe(request: Request, slug: str, rid: int):
    with get_db(config.db_path) as db:
        row = db.execute(
            "SELECT name FROM recipes WHERE id = ? AND profile_id = "
            "(SELECT id FROM profiles WHERE slug = ?)",
            (rid, slug)).fetchone()
        if row is None:
            return _page(request, slug, status_code=404)
        name = row["name"]
        db.execute("DELETE FROM recipes WHERE id = ?", (rid,))
    return _page(request, slug, toast=f"Deleted recipe “{name}”")


@router.post("/{slug}/recipes/{rid}/log", response_class=HTMLResponse)
async def log_serving(request: Request, slug: str, rid: int,
                      meal: str = Form("snack"),
                      servings: str = Form("1")):
    """Log a recipe, scaling per-serving nutrition by the servings count."""
    if meal not in MEALS:
        meal = "snack"
    try:
        n = float(str(servings).strip())
    except ValueError:
        n = 0.0
    if n <= 0:
        n = 1.0
    with get_db(config.db_path) as db:
        recipe = db.execute(
            """SELECT r.name, r.servings,
                      COALESCE(SUM(i.grams),0) g,
                      COALESCE(SUM(i.grams * COALESCE(i.kcal_per_100g,0)),0) / 100.0 kcal,
                      COALESCE(SUM(i.grams * COALESCE(i.protein_g_per_100g,0)),0) / 100.0 p,
                      COALESCE(SUM(i.grams * COALESCE(i.carbs_g_per_100g,0)),0) / 100.0 c,
                      COALESCE(SUM(i.grams * COALESCE(i.fat_g_per_100g,0)),0) / 100.0 f
               FROM recipes r LEFT JOIN recipe_ingredients i ON i.recipe_id = r.id
               WHERE r.id = ? AND r.profile_id =
                     (SELECT id FROM profiles WHERE slug = ?)
               GROUP BY r.id""", (rid, slug)).fetchone()
        if recipe is None:
            return _page(request, slug, status_code=404)
        s = recipe["servings"] or 1
        db.execute(
            """INSERT INTO entries (profile_id, meal, recipe_id, name_snapshot,
                   grams, kcal, protein_g, carbs_g, fat_g, logged_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (get_profile(db, slug)["id"], meal, rid, recipe["name"],
             round(recipe["g"] / s * n, 1),
             round(recipe["kcal"] / s * n, 1), round(recipe["p"] / s * n, 1),
             round(recipe["c"] / s * n, 1), round(recipe["f"] / s * n, 1),
             now_local()))
    from .helpers import servings_label
    return _page(request, slug,
                 toast=f"Logged {servings_label(n)} of {recipe['name']}")