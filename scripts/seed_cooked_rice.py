#!/usr/bin/env python3
"""Seed cooked-version quick-add foods from local USDA reference rows.

Package labels list *dry/raw* serving sizes (¼ cup dry rice = 52 g), but
the family logs what's actually on the plate — cooked. Estimating by
cooked volume against a dry label badly overstates calories: cooking
adds water, not energy, so 1 cup *cooked* white rice (~204 Cal) is far
from what 2 × ¼-cup dry servings imply (~360 Cal).

This script copies matched USDA whole-food rows into `foods` as global
quick-add entries (profile_id NULL, source='usda_seed') carrying a US
serving label, so the dashboard can show "1 cup cooked (158g)" and the
numbers always come from the real USDA database — never hand-typed.

Idempotent: re-running updates the seeded rows in place (matched by
name + source), never duplicates. Extend SEEDS for more staples.

Usage:
    .venv/bin/python scripts/seed_cooked_rice.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402

# (quick-add name, USDA description to copy nutrition from).
# Nutrition/serving weight are read from the local usda_foods row at
# runtime, so dataset refreshes flow through on re-run.
SEEDS = [
    ("Jasmine Rice, cooked", "Rice, white, cooked, no added fat"),
]

_NUTRIENT_COLS = ("kcal_per_100g", "protein_g_per_100g", "carbs_g_per_100g",
                  "fat_g_per_100g", "fiber_g_per_100g", "sugar_g_per_100g",
                  "sodium_mg_per_100g")


def _serving_label(usda_label: str | None, grams: float) -> str:
    """'1 cup, cooked' + 158 g -> '1 cup cooked (158g)', matching the
    label-photo serving style ('4 oz. (112g)', '1/4 cup (52g)')."""
    base = (usda_label or "").replace(",", "").strip() or "1 serving"
    return f"{base} ({grams:g}g)"


def main() -> None:
    cfg = load_config()
    with sqlite3.connect(cfg.db_path, timeout=30) as db:
        db.row_factory = sqlite3.Row
        seeded = updated = 0
        for name, description in SEEDS:
            row = db.execute(
                """SELECT fdc_id, description, serving_grams, serving_label,
                          kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                          fat_g_per_100g, fiber_g_per_100g, sugar_g_per_100g,
                          sodium_mg_per_100g
                   FROM usda_foods WHERE description = ?""",
                (description,)).fetchone()
            if row is None:
                sys.exit(f"USDA row not found: {description!r} — run "
                         "scripts/import_usda.py first.")
            if row["serving_grams"] is None:
                sys.exit(f"{description!r} has no serving_grams — run "
                         "scripts/seed_serving_sizes.py first.")
            vals = {c: row[c] for c in _NUTRIENT_COLS}
            label = _serving_label(row["serving_label"], row["serving_grams"])
            existing = db.execute(
                """SELECT id FROM foods
                   WHERE name = ? AND source = 'usda_seed'
                     AND profile_id IS NULL""", (name,)).fetchone()
            if existing:
                db.execute(
                    f"""UPDATE foods SET serving_grams = ?, serving_label = ?,
                              {', '.join(f'{c} = ?' for c in _NUTRIENT_COLS)},
                              updated_at = datetime('now', 'localtime')
                        WHERE id = ?""",
                    (row["serving_grams"], label,
                     *(vals[c] for c in _NUTRIENT_COLS), existing["id"]))
                updated += 1
            else:
                db.execute(
                    f"""INSERT INTO foods (profile_id, name, brand, source,
                              serving_grams, serving_label,
                              {', '.join(_NUTRIENT_COLS)}, created_at, updated_at)
                        VALUES (NULL, ?, NULL, 'usda_seed', ?, ?,
                              {', '.join('?' for _ in _NUTRIENT_COLS)},
                              datetime('now', 'localtime'),
                              datetime('now', 'localtime'))""",
                    (name, row["serving_grams"], label,
                     *(vals[c] for c in _NUTRIENT_COLS)))
                seeded += 1
            print(f"  {name}: {row['description']} -> {label}, "
                  f"{vals['kcal_per_100g']:.0f} kcal/100g")
        db.commit()

    print(f"Cooked-food seeds: {seeded} inserted, {updated} updated")


if __name__ == "__main__":
    main()
