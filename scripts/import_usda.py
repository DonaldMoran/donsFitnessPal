#!/usr/bin/env python3
"""Download USDA FoodData Central datasets and import them into the local DB.

Run once (and occasionally to refresh):  .venv/bin/python scripts/import_usda.py

Datasets (zips are public, no API key):
  - Foundation, SR Legacy, FNDDS (survey)  -> usda_foods table
  - Branded (US-only filter)               -> foods table (source='usda_branded')

The download-guides page is JS-rendered, so current zip names are scraped
from the site's Angular bundle; hardcoded fallbacks are used when scraping
fails or finds nothing newer. Note: SR Legacy is frozen at its final
2021-10-28 release (later foods moved into Foundation).
"""
from __future__ import annotations

import re
import sqlite3
import sys
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import load_config  # noqa: E402

BASE = "https://fdc.nal.usda.gov/fdc-datasets/"
GUIDES_URL = "https://fdc.nal.usda.gov/download-guides"
FALLBACK_URLS = {
    "foundation": BASE + "FoodData_Central_foundation_food_json_2026-10-29.zip",
    "sr_legacy": BASE + "FoodData_Central_sr_legacy_food_json_2021-10-28.zip",
    "branded": BASE + "FoodData_Central_branded_food_json_2026-10-29.zip",
    "survey": BASE + "FoodData_Central_survey_food_json_2024-10-31.zip",
}

# Nutrient IDs (FDC standard).
N_KCAL, N_PROTEIN, N_FAT, N_CARBS = 1008, 1003, 1004, 1005
N_FIBER, N_SUGAR, N_SODIUM = 1079, 1063, 1093

US_GTIN_PREFIXES = ("0", "3")  # GS1 US ranges start 000-139 / 300-399


PATTERNS = {
    "foundation": r"FoodData_Central_foundation_food_json_[\d-]+\.zip",
    "sr_legacy": r"FoodData_Central_sr_legacy_food_json_[\d-]+\.zip",
    "branded": r"FoodData_Central_branded_food_json_[\d-]+\.zip",
    "survey": r"FoodData_Central_survey_food_json_[\d-]+\.zip",
}


def _release_date(url: str) -> str:
    m = re.search(r"_(\d{4}-\d{2}(?:-\d{2})?)\.zip$", url)
    return m.group(1) if m else ""


def _latest_urls() -> dict[str, str]:
    """Scrape the FDC app bundle for current zip names; fall back to hardcoded.

    The guides page itself is JS-rendered, but its Angular bundle lists every
    published zip. A scraped name only wins if it's newer than the fallback
    (SR Legacy is frozen, so its fallback stays the winner).
    """
    urls = dict(FALLBACK_URLS)
    try:
        html = httpx.get(GUIDES_URL, timeout=30, follow_redirects=True).text
        m = re.search(r'src="(main-[A-Za-z0-9]+\.js)"', html)
        if not m:
            return urls
        js = httpx.get("https://fdc.nal.usda.gov/" + m.group(1),
                       timeout=60).text
        for key, pattern in PATTERNS.items():
            found = re.findall(pattern, js)
            if found:
                newest = max(found)  # ISO dates sort chronologically
                if _release_date(newest) > _release_date(urls[key]):
                    urls[key] = BASE + newest
    except httpx.HTTPError:
        pass
    return urls


def _download(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"  using cached {dest.name}")
        return
    print(f"  downloading {url}")
    with httpx.stream("GET", url, timeout=600, follow_redirects=True) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)


def _nutrients(food: dict) -> dict[int, float]:
    out: dict[int, float] = {}
    for fn in food.get("foodNutrients", []):
        nid = fn.get("nutrient", {}).get("id") or fn.get("nutrientId")
        amt = fn.get("amount")
        if nid and amt is not None:
            out.setdefault(nid, amt)
    return out


def _iter_foods(z: zipfile.ZipFile):
    """Yield food dicts from a dataset zip without loading it all at once.

    The Branded JSON is ~3 GB; decode its single top-level array element by
    element so peak memory stays manageable. (Root key varies per dataset:
    "FoundationFoods", "SRLegacyFoods", "SurveyFoods", "BrandedFoods".)
    """
    import json
    name = next(f for f in z.namelist() if f.endswith(".json"))
    with z.open(name) as fh:
        text = fh.read().decode("utf-8")
    dec = json.JSONDecoder()
    idx = text.index("[") + 1  # start of the foods array
    n = len(text)
    while idx < n:
        while idx < n and text[idx] in " \t\r\n,":
            idx += 1
        if idx >= n or text[idx] == "]":
            return
        obj, idx = dec.raw_decode(text, idx)
        yield obj


def _import_core(db: sqlite3.Connection, zip_path: Path, data_type: str) -> int:
    rows = []
    with zipfile.ZipFile(zip_path) as z:
        for food in _iter_foods(z):
            desc = (food.get("description") or "").strip()
            if not desc:
                continue
            nut = _nutrients(food)
            rows.append((
                food.get("fdcId"), data_type, desc[:255],
                nut.get(N_KCAL), nut.get(N_PROTEIN), nut.get(N_CARBS),
                nut.get(N_FAT), nut.get(N_FIBER), nut.get(N_SUGAR),
                nut.get(N_SODIUM), None, None,
            ))
    # Upsert: refresh nutrients but keep serving_grams / serving_label —
    # those are seeded by scripts/seed_serving_sizes.py and must survive
    # dataset re-imports (INSERT OR REPLACE would wipe them back to NULL).
    db.executemany(
        """INSERT INTO usda_foods
           (fdc_id, data_type, description, kcal_per_100g, protein_g_per_100g,
            carbs_g_per_100g, fat_g_per_100g, fiber_g_per_100g, sugar_g_per_100g,
            sodium_mg_per_100g, serving_grams, serving_label)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(fdc_id) DO UPDATE SET
             data_type = excluded.data_type,
             description = excluded.description,
             kcal_per_100g = excluded.kcal_per_100g,
             protein_g_per_100g = excluded.protein_g_per_100g,
             carbs_g_per_100g = excluded.carbs_g_per_100g,
             fat_g_per_100g = excluded.fat_g_per_100g,
             fiber_g_per_100g = excluded.fiber_g_per_100g,
             sugar_g_per_100g = excluded.sugar_g_per_100g,
             sodium_mg_per_100g = excluded.sodium_mg_per_100g""", rows)
    return len(rows)


def _is_us_branded(food: dict) -> bool:
    gtin = str(food.get("gtinUpc") or "")
    return bool(gtin) and gtin[0] in US_GTIN_PREFIXES


# Physical hard limits for per-100g values. The branded dataset contains
# package-scale errors (whole-package amounts reported as per-100g, e.g. a
# "pork tenderloin, 1 piece" claiming 3000 kcal / 575 g protein). No real
# food exceeds ~940 kcal/100g — pure fats/oils top out around there — and no
# food can contain more than 100 g of a single macro per 100 g. A naive
# Atwater cross-check was rejected: this dataset often has missing/partial
# macros with correct kcal, so kcal is the more reliable number.
MAX_KCAL_PER_100G = 1000.0
MAX_MACRO_G_PER_100G = 100.0


def _is_plausible(kcal, protein, carbs, fat) -> bool:
    """False for physically impossible per-100g values (branded data errors)."""
    if kcal is not None and kcal > MAX_KCAL_PER_100G:
        return False
    return all(v is None or v <= MAX_MACRO_G_PER_100G
               for v in (protein, carbs, fat))


def _import_branded(db: sqlite3.Connection, zip_path: Path) -> tuple[int, int]:
    rows = []
    skipped = 0
    with zipfile.ZipFile(zip_path) as z:
        for food in _iter_foods(z):
            if not _is_us_branded(food):
                continue
            desc = (food.get("description") or "").strip()
            brand = (food.get("brandOwner") or food.get("brandName") or "").strip()
            if not desc:
                continue
            nut = _nutrients(food)
            kcal = nut.get(N_KCAL)
            if not kcal:
                continue
            protein, carbs, fat = nut.get(N_PROTEIN), nut.get(N_CARBS), nut.get(N_FAT)
            if not _is_plausible(kcal, protein, carbs, fat):
                skipped += 1
                continue
            # serving_size looks like "100.0 GRAM" or "1.00 BAR"
            serving_g = None
            ss = food.get("servingSize") or ""
            m = re.match(r"([\d.]+)\s*GRAM", str(ss), re.I)
            if m:
                serving_g = float(m.group(1))
            rows.append((desc[:255], brand[:120] or None, "usda_branded",
                         str(food.get("gtinUpc") or "") or None,
                         kcal, protein, carbs, fat, nut.get(N_FIBER), nut.get(N_SUGAR),
                         nut.get(N_SODIUM), serving_g, None))
    db.executemany(
        """INSERT INTO foods
           (profile_id, name, brand, source, barcode, kcal_per_100g,
            protein_g_per_100g, carbs_g_per_100g, fat_g_per_100g,
            fiber_g_per_100g, sugar_g_per_100g, sodium_mg_per_100g,
            serving_grams, serving_label)
           VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    return len(rows), skipped


def main() -> None:
    cfg = load_config()
    cfg.usda_dir.mkdir(parents=True, exist_ok=True)
    urls = _latest_urls()

    with sqlite3.connect(cfg.db_path, timeout=30) as db:
        db.execute("PRAGMA foreign_keys = ON")
        for key, data_type in (("foundation", "Foundation"),
                               ("sr_legacy", "SR Legacy"),
                               ("survey", "FNDDS")):
            dest = cfg.usda_dir / urls[key].rsplit("/", 1)[-1]
            _download(urls[key], dest)
            n = _import_core(db, dest, data_type)
            print(f"  {data_type}: {n} foods imported")
        already = db.execute("SELECT COUNT(*) FROM foods "
                             "WHERE source='usda_branded'").fetchone()[0]
        if already:
            print(f"  Branded (US): {already} already imported — skipping")
        else:
            dest = cfg.usda_dir / urls["branded"].rsplit("/", 1)[-1]
            _download(urls["branded"], dest)
            n, skipped = _import_branded(db, dest)
            msg = f"  Branded (US): {n} products imported"
            if skipped:
                msg += f" ({skipped} implausible rows filtered out)"
            print(msg)

    total = sqlite3.connect(cfg.db_path).execute(
        "SELECT (SELECT COUNT(*) FROM usda_foods) + (SELECT COUNT(*) FROM foods "
        "WHERE source='usda_branded')").fetchone()[0]
    print(f"Done. {total} foods available for search.")


if __name__ == "__main__":
    main()
