"""Natural-language food entry via local LLM.

Flow: user types a casual description -> LLM parses it into food items
(NEVER nutrition numbers) -> each item is matched against the local USDA /
custom-food databases -> user reviews on a confirm page (with alternative
match chips) -> entries are logged only after confirmation.
"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .food_search import search
from .helpers import MEALS, get_profile, now_local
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

MATCH_PROMPT = """You pick the best food-database match for a calorie tracker.

Each item shows a food query and numbered candidate foods from a nutrition database. Pick the one candidate that best represents what the user meant by the query:
- Prefer the plainest, most generic version of the food: "egg" means "Egg, whole, raw", not "Egg, creamed" or "Egg, deviled".
- If the query names a specific preparation or variety ("scrambled eggs", "rye bread"), pick the candidate matching that.
- If two candidates have the same name, prefer the one that shows a serving size.
- Never pick a candidate that is a completely different food.

Return ONLY JSON, no prose: {"picks": [{"item": <item number>, "pick": <candidate number>}]}, with one entry per item."""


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
        # Counted units: the matched food's own serving size, scaled by how
        # many were asked for — "2 eggs" must not log as a single egg.
        per = float(food["serving_grams"]) if food and food.get("serving_grams") else 100.0
        return round(qty * per, 1)
    if unit in _VOLUME_TO_GRAMS:
        return round(qty * _VOLUME_TO_GRAMS[unit], 1)
    try:
        return round(to_grams(qty, unit), 1)
    except ValueError:
        return 100.0


async def _rerank_matches(items: list[dict]) -> None:
    """Let the LLM choose the best USDA candidate for each item, in place.

    The SQL ranking can't tell a plain "egg" from prepared variants
    ("Egg, creamed" sorts above "Egg, whole, raw"), so one extra LLM call
    reorders the USDA candidates within each item. The user's own foods
    (custom/recipe/branded) keep their positions. Any failure keeps the
    database order — match choice must never break food entry.
    """
    todo = []  # (item, usda candidates) for items with a real choice
    for it in items:
        pool = ([it["match"]] if it["match"] else []) + it["alts"]
        usda = [m for m in pool if m["kind"] == "usda"]
        if len(usda) >= 2:
            todo.append((it, usda))
    if not todo:
        return
    blocks = []
    for n, (it, usda) in enumerate(todo, 1):
        # Serving labels disambiguate same-named rows across datasets
        # ("Bread, rye" exists with and without portion data).
        cands = "\n".join(
            f"  {i}. {m['name']}"
            + (f" ({m['serving_label']})" if m.get("serving_label") else "")
            for i, m in enumerate(usda, 1))
        blocks.append(f'Item {n}: "{it["query"]}"\n{cands}')
    try:
        raw = await chat(config.llm, [
            {"role": "system", "content": MATCH_PROMPT},
            {"role": "user", "content": "\n\n".join(blocks)},
        ], json_mode=True)
        picks = {int(p["item"]): int(p["pick"])
                 for p in extract_json(raw)["picks"]}
    except (RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return  # LLM unavailable or odd output — keep database order
    for n, (it, usda) in enumerate(todo, 1):
        pick = picks.get(n)
        if pick is None or not 1 <= pick <= len(usda):
            continue
        chosen = usda[pick - 1]
        # Replace the USDA slots in the pool with the chosen one first,
        # leaving custom/recipe/branded entries exactly where they were.
        pool = ([it["match"]] if it["match"] else []) + it["alts"]
        slots = [j for j, m in enumerate(pool) if m["kind"] == "usda"]
        new_usda = [chosen] + [m for m in usda if m is not chosen]
        for slot, m in zip(slots, new_usda):
            pool[slot] = m
        it["match"] = pool[0]
        it["alts"] = pool[1:5]


@router.get("/{slug}/ai", response_class=HTMLResponse)
async def ai_page(request: Request, slug: str, meal: str = "", date: str = ""):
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
         "default_meal": meal, "date": date})


@router.post("/{slug}/ai/parse", response_class=HTMLResponse)
async def ai_parse(request: Request, slug: str,
                   text: str = Form(...), meal: str = Form(""),
                   date: str = Form("")):
    from .routes_log import _dashboard
    text = text.strip()
    if not text:
        return _dashboard(request, slug, warning="Type what you ate first.",
                          date=date)
    if meal not in MEALS:
        meal = ""
    try:
        data = await _parse_with_llm(text, meal or "snack")
    except RuntimeError as exc:
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal, "error": str(exc), "date": date},
            status_code=502)
    except (ValueError, KeyError):
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal, "date": date,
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
            items.append({
                "query": query,
                "qty": qty,
                "unit": unit,
                "meal": data.get("meal") if data.get("meal") in MEALS else (meal or "snack"),
                "match": matches[0] if matches else None,
                "alts": matches[1:5],
            })
    if not items:
        return templates.TemplateResponse(request, "ai.html", {
            "profile": {"name": slug}, "slug": slug, "meals": MEALS,
            "default_meal": meal, "date": date,
            "error": "No foods found in that description — try naming them."},
            status_code=422)
    await _rerank_matches(items)
    for it in items:
        it["grams"] = _default_grams(it["qty"], it["unit"], it["match"])
    return templates.TemplateResponse(request, "ai_confirm.html", {
        "profile": {"name": slug}, "slug": slug, "text": text,
        "items_json": json.dumps(items), "default_meal": meal or "snack",
        "date": date})


@router.post("/{slug}/ai/log", response_class=HTMLResponse)
async def ai_log(request: Request, slug: str,
                 kinds: list[str] = Form(...),
                 food_ids: list[int] = Form(...),
                 grams: list[float] = Form(...),
                 meals: list[str] = Form(default=[]),
                 date: str = Form("")):
    """Log the confirmed items. Nutrition always recomputed from local DB."""
    from .routes_log import _dashboard, _resolve_date, _stamp
    from .food_search import get_by_id
    view_date = _resolve_date(date)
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
                       name_snapshot, grams, kcal, protein_g, carbs_g, fat_g,
                       logged_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (pid, meal,
                 food_id if kind != "usda" else None,
                 food_id if kind == "usda" else None,
                 food["name"], round(g, 1),
                 round((food["kcal_per_100g"] or 0) * factor, 1),
                 round((food["protein_g_per_100g"] or 0) * factor, 1),
                 round((food["carbs_g_per_100g"] or 0) * factor, 1),
                 round((food["fat_g_per_100g"] or 0) * factor, 1),
                 _stamp(view_date)))
            logged += 1
    if logged == 0:
        return _dashboard(request, slug, warning="Nothing to log.", date=date)
    msg = f"Logged {logged} item{'s' if logged > 1 else ''}"
    if view_date != now_local()[:10]:
        d = datetime.strptime(view_date, "%Y-%m-%d")
        msg += f" for {d:%b} {d.day}"
    return _dashboard(request, slug, toast=msg, date=date)
