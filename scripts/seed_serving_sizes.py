#!/usr/bin/env python3
"""Seed natural serving sizes into usda_foods from the FNDDS survey data.

Run after scripts/import_usda.py (and again whenever the survey zip is
refreshed):

    .venv/bin/python scripts/seed_serving_sizes.py          # fill blanks only
    .venv/bin/python scripts/seed_serving_sizes.py --force  # overwrite all

Only the FNDDS survey dataset ships portion data (`foodPortions` with real
gram weights); Foundation / SR Legacy rows have none. For every surveyed food
we pick one representative portion:

  1. usable filter — gramWeight > 0 and <= 3000 g, drop the "Quantity not
     specified" modifiers (90000 / 90003 / 90007), empty descriptions and
     "Guideline ..." lines;
  2. prefer natural-unit portions (modifier starts with 6, e.g. "1 egg");
  3. within that pool prefer descriptions containing medium / regular / fruit
     — USDA orders portions small-first, so the plain lowest-sequence pick
     often lands on a "mini" portion (5 g cookie) instead of a realistic one;
  4. otherwise take the lowest sequenceNumber.

Writes serving_grams + serving_label. By default only rows whose serving is
still NULL are touched, so re-running is safe; --force overwrites everything
matched. import_usda.py preserves existing serving values on re-import, so
seeded sizes survive dataset refreshes.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402

SURVEY_ZIP_PATTERN = "FoodData_Central_survey_food_json_*.zip"
INNER_JSON = "surveyDownload.json"

# "Quantity not specified" modifier variants — never a real serving size.
QTY_UNSPECIFIED = {"90000", "90003", "90007"}
MAX_PORTION_G = 3000.0
# USDA sorts portions small-first; these words mark the realistic default.
DEFAULT_WORDS = ("medium", "regular", "fruit")


def _find_survey_zip(usda_dir: Path) -> Path:
    zips = sorted(usda_dir.glob(SURVEY_ZIP_PATTERN))
    if not zips:
        sys.exit(f"No survey zip in {usda_dir} — run scripts/import_usda.py first.")
    return zips[-1]  # filenames carry ISO dates, so lexicographic = chronological


def _load_survey_foods(zip_path: Path) -> list[dict]:
    with zipfile.ZipFile(zip_path) as zf:
        with zf.open(INNER_JSON) as fh:
            return json.load(fh).get("SurveyFoods", [])


def _usable(portion: dict) -> bool:
    gram = portion.get("gramWeight")
    desc = (portion.get("portionDescription") or "").strip()
    if gram is None or not 0 < float(gram) <= MAX_PORTION_G:
        return False
    if str(portion.get("modifier") or "") in QTY_UNSPECIFIED:
        return False
    return bool(desc) and not desc.startswith("Guideline")


def pick_portion(food: dict) -> dict | None:
    """The single best default serving for a surveyed food (None if none fit)."""
    pool = [p for p in (food.get("foodPortions") or []) if _usable(p)]
    if not pool:
        return None
    natural = [p for p in pool if str(p.get("modifier") or "").startswith("6")]
    pool = natural or pool

    def rank(p: dict):
        desc = (p.get("portionDescription") or "").lower()
        preferred = 0 if any(w in desc for w in DEFAULT_WORDS) else 1
        return preferred, p.get("sequenceNumber") or 0

    return min(pool, key=rank)


def main() -> None:
    force = "--force" in sys.argv[1:]
    cfg = load_config()
    zip_path = _find_survey_zip(cfg.usda_dir)
    foods = _load_survey_foods(zip_path)

    picks: dict[int, tuple[float, str]] = {}
    no_portion = 0
    for food in foods:
        fdc_id = food.get("fdcId")
        portion = pick_portion(food)
        if fdc_id is None or portion is None:
            no_portion += 1
            continue
        picks[int(fdc_id)] = (round(float(portion["gramWeight"]), 1),
                              portion["portionDescription"].strip())

    blank_only = "" if force else " AND serving_grams IS NULL"
    with sqlite3.connect(cfg.db_path, timeout=30) as db:
        updated = 0
        for fdc_id, (grams, label) in picks.items():
            cur = db.execute(
                "UPDATE usda_foods SET serving_grams = ?, serving_label = ? "
                "WHERE fdc_id = ?" + blank_only, (grams, label, fdc_id))
            updated += cur.rowcount
        db.commit()

    print(f"Survey foods with a usable portion: {len(picks)} / {len(foods)}")
    print(f"Serving sizes {'written' if force else 'seeded'}: {updated} rows")
    if no_portion:
        print(f"({no_portion} surveyed foods had no usable portion — left blank)")


if __name__ == "__main__":
    main()
