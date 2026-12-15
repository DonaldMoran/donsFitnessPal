"""Barcode scanning + nutrition-label photo extraction.

Barcode: local DB first, then Open Food Facts (live) as fallback.
Label photo: LLM vision reads the printed values; user confirms before
anything is saved. Nutrition from a photo is treated as a custom food.
"""
from __future__ import annotations

import base64
import re
from io import BytesIO

import httpx
from PIL import Image, ImageOps

try:  # optional: lets us decode HEIC photos from iPhones' photo libraries
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .helpers import MEALS, get_profile, now_local
from .llm import chat_vision, extract_json
from .units import to_grams

router = APIRouter(prefix="/p")

templates = None
config: AppConfig = None

OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
OFF_FIELDS = ("product_name,brands,serving_size,quantity,"
              "nutriments.energy-kcal_100g,nutriments.energy_100g,"
              "nutriments.proteins_100g,nutriments.carbohydrates_100g,"
              "nutriments.fat_100g,nutriments.saturated-fat_100g,"
              "nutriments.fiber_100g,nutriments.sugars_100g,"
              "nutriments.sodium_100g")

LABEL_PROMPT = """Read the nutrition facts label in this photo.
Return ONLY a JSON object, no prose:
{"name": "<food or product name>", "brand": "<brand or null>",
 "serving_size_text": "<serving size line as printed, or null>",
 "serving_grams": <grams for one serving, or null>,
 "kcal": <Calories per serving>, "protein_g": <per serving>,
 "carbs_g": <per serving>, "fat_g": <per serving>,
 "fiber_g": <or null>, "sugar_g": <or null>, "sodium_mg": <or null>}

Rules:
- Values are PER SERVING exactly as printed on the label.
- serving_grams: convert the printed serving size to grams when possible
  (e.g. "1 cup" milk ≈ 240, "1 bar" ≈ its weight in g); null if unknown.
- Use null for anything not visible. Never guess numbers that aren't there."""


async def _off_lookup(code: str) -> dict | None:
    """Fetch + normalize a product from Open Food Facts. None if not found."""
    url = OFF_URL.format(code=code) + "?fields=" + OFF_FIELDS
    try:
        async with httpx.AsyncClient(
                timeout=15,
                headers={"User-Agent": "donsFitnessPal/1.0 (self-hosted)"}) as client:
            r = await client.get(url)
            data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    prod = data.get("product") or {}
    nut = prod.get("nutriments") or {}
    kcal = nut.get("energy-kcal_100g")
    if kcal is None and nut.get("energy_100g") is not None:
        kcal = round(nut["energy_100g"] / 4.184, 1)  # kJ -> kcal
    name = (prod.get("product_name") or "").strip()
    if not name:
        return None
    serving_g = None
    m_serving = prod.get("serving_size") or ""
    m = re.match(r"([\d.]+)\s*g", str(m_serving), re.I)
    if m:
        serving_g = float(m.group(1))
    sodium_g = nut.get("sodium_100g")
    return {
        "name": name[:255],
        "brand": (prod.get("brands") or "").strip()[:120] or None,
        "kcal_per_100g": kcal,
        "protein_g_per_100g": nut.get("proteins_100g"),
        "carbs_g_per_100g": nut.get("carbohydrates_100g"),
        "fat_g_per_100g": nut.get("fat_100g"),
        "fiber_g_per_100g": nut.get("fiber_100g"),
        "sugar_g_per_100g": nut.get("sugars_100g"),
        "sodium_mg_per_100g": round(sodium_g * 1000, 1) if sodium_g is not None else None,
        "serving_grams": serving_g,
        "serving_label": m_serving.strip() or None,
        "source": "off",
    }


def _valid_meal(value: str) -> str:
    """Return value if it's a known meal, else '' (no meal context)."""
    return value if value in MEALS else ""


@router.get("/{slug}/scan", response_class=HTMLResponse)
async def scan_page(request: Request, slug: str):
    from .routes_log import _dashboard
    meal = _valid_meal(request.query_params.get("meal", ""))
    date = request.query_params.get("date", "")
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
    if profile is None:
        return _dashboard(request, slug, status_code=404)
    return templates.TemplateResponse(
        request, "scan.html", {"profile": dict(profile), "slug": slug,
                               "meal": meal, "date": date})


@router.post("/{slug}/barcode", response_class=HTMLResponse)
async def barcode_lookup(request: Request, slug: str,
                         code: str = Form(...), meal: str = Form(""),
                         date: str = Form("")):
    from .routes_log import _dashboard
    meal = _valid_meal(meal)
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) < 6:
        return _dashboard(request, slug, warning="That barcode looks too short.",
                          date=date)

    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        row = db.execute("SELECT * FROM foods WHERE barcode = ?",
                         (code,)).fetchone()
        if row:
            food = dict(row)
            food["id"] = food["id"]
            cached = True
        else:
            food = None
            cached = False

    if food is None and config.food_data.open_food_facts:
        fetched = await _off_lookup(code)
        if fetched:
            with get_db(config.db_path) as db:
                cur = db.execute(
                    """INSERT INTO foods (profile_id, name, brand, source, barcode,
                           kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                           fat_g_per_100g, fiber_g_per_100g, sugar_g_per_100g,
                           sodium_mg_per_100g, serving_grams, serving_label,
                           created_at, updated_at)
                       VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (fetched["name"], fetched["brand"], fetched["source"], code,
                     fetched["kcal_per_100g"], fetched["protein_g_per_100g"],
                     fetched["carbs_g_per_100g"], fetched["fat_g_per_100g"],
                     fetched["fiber_g_per_100g"], fetched["sugar_g_per_100g"],
                     fetched["sodium_mg_per_100g"], fetched["serving_grams"],
                     fetched["serving_label"], now_local(), now_local()))
                food = dict(db.execute("SELECT * FROM foods WHERE id = ?",
                                       (cur.lastrowid,)).fetchone())
                cached = False

    if food is None:
        return _dashboard(request, slug, date=date,
                          warning=f"No product found for barcode {code}. "
                                  "Try a label photo instead.")
    return templates.TemplateResponse(request, "scan_result.html", {
        "profile": {"name": slug}, "slug": slug, "meals": MEALS,
        "food": food, "cached": cached, "barcode": code, "meal": meal,
        "date": date})


@router.post("/{slug}/label-photo", response_class=HTMLResponse)
async def label_photo(request: Request, slug: str,
                      photo: UploadFile | None = File(None),
                      meal: str = Form(""), date: str = Form("")):
    from .routes_log import _dashboard
    meal = _valid_meal(meal)
    # Optional so a dropped field shows a friendly warning instead of 422.
    data = await photo.read() if photo is not None else b""
    if not data:
        return _dashboard(request, slug, warning="No photo received — try again.",
                          date=date)
    try:
        raw = await chat_vision(config.llm, LABEL_PROMPT,
                                _b64(_prepare_photo(data)), json_mode=True)
        result = extract_json(raw)
    except RuntimeError as exc:
        if "timed out" in str(exc).lower():
            return _dashboard(request, slug, date=date,
                              warning="Reading the label took too long — try "
                                      "again with a closer, flatter photo.")
        return _dashboard(request, slug, warning=f"Vision failed: {exc}",
                          date=date)
    except ValueError:
        return _dashboard(request, slug, date=date,
                          warning="Couldn't read a nutrition label in that photo. "
                                  "Try closer, flatter, better lit.")
    if not isinstance(result, dict) or result.get("kcal") is None:
        return _dashboard(request, slug, date=date,
                          warning="That photo doesn't look like a nutrition label.")
    return templates.TemplateResponse(request, "label_review.html", {
        "profile": {"name": slug}, "slug": slug, "meals": MEALS,
        "r": result, "meal": meal, "date": date})


# Vision models read ~1500px images just as well as 4000px ones, but much
# faster. iPhone originals are 3000-4000px and can take half a minute or more.
VISION_MAX_SIDE = 1568


def _prepare_photo(data: bytes) -> bytes:
    """Fix EXIF orientation and downscale for fast, reliable vision reads.

    Falls back to the original bytes if the image can't be decoded (e.g. an
    exotic format), so behavior degrades to what it was before.
    """
    try:
        img = Image.open(BytesIO(data))
        img = ImageOps.exif_transpose(img)
        if max(img.size) > VISION_MAX_SIDE:
            ratio = VISION_MAX_SIDE / max(img.size)
            img = img.resize((max(1, round(img.width * ratio)),
                              max(1, round(img.height * ratio))),
                             Image.Resampling.LANCZOS)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = BytesIO()
        img.save(buf, "JPEG", quality=85)
        return buf.getvalue()
    except Exception:
        return data


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@router.post("/{slug}/label-save", response_class=HTMLResponse)
async def label_save(request: Request, slug: str,
                     name: str = Form(...), brand: str = Form(""),
                     serving_grams: float = Form(100),
                     serving_label: str = Form(""),
                     kcal: float = Form(...), protein_g: float = Form(0),
                     carbs_g: float = Form(0), fat_g: float = Form(0),
                     fiber_g: str = Form(""), sugar_g: str = Form(""),
                     sodium_mg: str = Form(""),
                     log_now: int = Form(0), meal: str = Form("snack"),
                     qty: str = Form("1"), unit: str = Form("serving"),
                     date: str = Form("")):
    """Save the reviewed label data as a custom food; optionally log it.

    When logging, unit='serving' treats qty as the number of servings
    (fractions allowed) and scales the label's per-serving numbers.
    """
    from .routes_log import _dashboard, _resolve_date, _stamp
    from .helpers import servings_label
    from datetime import datetime
    name = name.strip()
    if not name:
        return _dashboard(request, slug, warning="Food name is required.",
                          date=date)
    if serving_grams <= 0:
        serving_grams = 100.0
    factor = 100.0 / serving_grams

    def _opt(v: str) -> float | None:
        try:
            return float(v)
        except ValueError:
            return None

    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        cur = db.execute(
            """INSERT INTO foods (profile_id, name, brand, source,
                   kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                   fat_g_per_100g, fiber_g_per_100g, sugar_g_per_100g,
                   sodium_mg_per_100g, serving_grams, serving_label,
                   created_at, updated_at)
               VALUES (?,?,?,'label_photo',?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, name, brand.strip() or None,
             kcal * factor, protein_g * factor, carbs_g * factor, fat_g * factor,
             _opt(fiber_g), _opt(sugar_g), _opt(sodium_mg),
             serving_grams, serving_label.strip() or None,
             now_local(), now_local()))
        food_id = cur.lastrowid
        toast = f"Saved {name}"
        if log_now:
            if meal not in MEALS:
                meal = "snack"
            try:
                qty_n = float(str(qty).strip())
            except ValueError:
                qty_n = 0.0
            if unit == "serving":
                n = qty_n if qty_n > 0 else 1.0
                grams = (serving_grams if n == 1
                         else round(serving_grams * n, 1))
                label = (serving_label.strip() or f"{grams:g} g") if n == 1 \
                    else servings_label(n)
            else:
                try:
                    grams = round(to_grams(qty_n, unit), 1)
                except ValueError:
                    grams = serving_grams
                label = serving_label.strip() or f"{grams:g} g"
            f = grams / serving_grams
            view_date = _resolve_date(date)
            db.execute(
                """INSERT INTO entries (profile_id, meal, food_id, name_snapshot,
                       grams, kcal, protein_g, carbs_g, fat_g, logged_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (pid, meal, food_id, name, round(grams, 1),
                 round(kcal * f, 1), round(protein_g * f, 1),
                 round(carbs_g * f, 1), round(fat_g * f, 1),
                 _stamp(view_date)))
            toast = f"Logged {name} ({label})"
            if view_date != now_local()[:10]:
                d = datetime.strptime(view_date, "%Y-%m-%d")
                toast += f" for {d:%b} {d.day}"
    return _dashboard(request, slug, toast=toast, date=date)
