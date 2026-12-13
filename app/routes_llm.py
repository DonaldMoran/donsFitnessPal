"""Natural-language food entry via local LLM.

Flow: user types a casual description -> LLM parses it into food items
(NEVER nutrition numbers) -> each item is matched against the local USDA /
custom-food databases -> user reviews on a confirm page (with alternative
match chips) -> entries are logged only after confirmation.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .food_search import search
from .helpers import MEALS, get_profile
from .llm import chat, extract_json
from .units import to_grams

router = APIRouter(prefix="/p")

templates = None
config: AppConfig = None

PARSE_PROMPT = """You parse casual food descriptions into structured JSON for a calorie tracker.

Return ONLY a JSON object, no prose:
{"meal": "<breakfast|lunch|dinner|snack>", "items": [{"query": "<food>", "qty": <number>, "unit": "<unit>"}]}

Rules:
- Split the description into individual foods, one item per food.
- query: a simple food name with NO quantities or amounts ("scrambled egg", not "2 eggs").
- qty: how many the user said; 1 if not stated.
- unit: one of g, oz, cup, tbsp, tsp, piece, slice, serving, ml. Use "serving" if not stated.
- meal: use the meal the user mentions if any, otherwise the default meal given.
- Never invent nutrition numbers."""


async def _parse_with_llm(text: str, meal: str) -> dict:
    raw = await chat(config.llm, [
        {"role": "system", "content": PARSE_PROMPT},
        {"role": "user", "content": f"Default meal: {meal}. Description: {text}"},
    ], json_mode=True)
    data = extract_json(raw)
    if isinstance(data, list):
        data = {"meal": meal, "items": data}
    if not isinstance(data, dict) or not data.get("items"):
        raise ValueError("LLM returned no food items.")
    return data


# Volume units approximated at water density (g). Real densities vary by
# food (1 cup of flour ≈ 120 g, oil ≈ 218 g); the confirm page lets the
# user correct the number, so a sane starting point is fine.
_VOLUME_TO_GRAMS = {"cup": 240.0, "ml": 1.0, "tbsp": 15.0, "tsp": 5.0}


def _default_grams(qty: float, unit: str, food: dict | None) -> float:
    """Best-effort default grams for an item before user edits."""
    if unit in ("serving", "piece", "slice"):
        # Counted units: prefer the matched food's own serving size.
        if food and food.get("serving_grams"):
            return round(float(food["serving_grams"]), 1)
        return 100.0
    if unit in _VOLUME_TO_GRAMS:
        return round(qty * _VOLUME_TO_GRAMS[unit], 1)
    try:
        return round(to_grams(qty, unit), 1)
    except ValueError:
        return 100.0


@router.get("/{slug}/ai", response_class=HTMLResponse)
async def ai_page(request: Request, slug: str, meal: str = ""):
    from .routes_log import _dashboard  # reuse for 404 handling
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
    if profile is None:
        return _dashboard(request, slug, status_code=404)
    if meal not in MEALS:
        meal = ""
    return templates.TemplateResponse(
        request, "ai.html",
        {"profile": dict(profile), "slug": slug, "meals": MEALS,
         "default_meal": meal})


@router.post("/{slug}/ai/parse", response_class=HTMLResponse)
async def ai_parse(request: Request, slug: str,
                   text: str = Form(...), meal: str = Form("")):
    from .routes_log import _dashboard
    text = text.strip()
    if not text:
        return _dashboard(request, slug, warning="Type what you ate first.")
    if meal not in MEALS:
        meal = ""
    try:
        data = await _parse_with_llm(text, meal or "snack")
    except RuntimeError as exc:
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal, "error": str(exc)}, status_code=502)
    except (ValueError, KeyError):
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal,
            "error": "Couldn't understand that — try rephrasing."},
            status_code=422)

    items = []
    with get_db(config.db_path) as db:
        for it in data.get("items", [])[:12]:
            query = str(it.get("query") or "").strip()
            if not query:
                continue
            qty = float(it.get("qty") or 1)
            unit = str(it.get("unit") or "serving")
            if unit not in ("g", "oz", "lb", "cup", "tbsp", "tsp", "ml",
                            "piece", "slice", "serving"):
                unit = "serving"
            matches = search(db, query, limit=5)
            best = matches[0] if matches else None
            items.append({
                "query": query,
                "qty": qty,
                "unit": unit,
                "meal": data.get("meal") if data.get("meal") in MEALS else (meal or "snack"),
                "grams": _default_grams(qty, unit, best),
                "match": best,
                "alts": matches[1:5],
            })
    if not items:
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal,
            "error": "No foods found in that description — try naming them."},
            status_code=422)
    return templates.TemplateResponse(request, "ai_confirm.html", {
        "profile": {"name": slug}, "slug": slug, "text": text,
        "items_json": json.dumps(items), "default_meal": meal or "snack"})


@router.post("/{slug}/ai/log", response_class=HTMLResponse)
async def ai_log(request: Request, slug: str,
                 kinds: list[str] = Form(...),
                 food_ids: list[int] = Form(...),
                 grams: list[float] = Form(...),
                 meals: list[str] = Form(default=[])):
    """Log the confirmed items. Nutrition always recomputed from local DB."""
    from .routes_log import _dashboard
    from .food_search import get_by_id
    logged = 0
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        for i, (kind, food_id, g) in enumerate(zip(kinds, food_ids, grams)):
            if food_id <= 0 or g <= 0:
                continue
            meal = meals[i] if i < len(meals) and meals[i] in MEALS else "snack"
            food = get_by_id(db, kind, food_id)
            if food is None:
                continue
            factor = g / 100.0
            db.execute(
                """INSERT INTO entries (profile_id, meal, food_id, usda_fdc_id,
                       name_snapshot, grams, kcal, protein_g, carbs_g, fat_g)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (pid, meal,
                 food_id if kind != "usda" else None,
                 food_id if kind == "usda" else None,
                 food["name"], round(g, 1),
                 round((food["kcal_per_100g"] or 0) * factor, 1),
                 round((food["protein_g_per_100g"] or 0) * factor, 1),
                 round((food["carbs_g_per_100g"] or 0) * factor, 1),
                 round((food["fat_g_per_100g"] or 0) * factor, 1)))
            logged += 1
    if logged == 0:
        return _dashboard(request, slug, warning="Nothing to log.")
    return _dashboard(request, slug, toast=f"Logged {logged} item{'s' if logged > 1 else ''}")
