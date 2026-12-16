"""Shared query helpers for profile routes."""
from __future__ import annotations

import sqlite3
from datetime import datetime

MEALS = ["breakfast", "lunch", "dinner", "snack"]


def now_local() -> str:
    """Local-clock timestamp string, same format as SQLite's
    datetime('now', 'localtime'). Every INSERT passes this explicitly so
    logged times always follow the host's local clock — the dashboard's
    'today' is computed from the same clock, so evening logs land on the
    same day instead of rolling into tomorrow's UTC date."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# Sanity thresholds (per-entry). Warnings only — never blocks.
MAX_ENTRY_KCAL = 1500.0
MAX_ENTRY_GRAMS = 1500.0


def get_profile(db: sqlite3.Connection, slug: str):
    return db.execute("SELECT * FROM profiles WHERE slug = ?", (slug,)).fetchone()


def servings_label(qty: float) -> str:
    """Pluralized serving count: '1 serving', '6 servings', '0.25 serving'."""
    q = f"{qty:g}"
    return f"{q} serving" if qty == 1 else f"{q} servings"


# US fraction glyphs for pretty serving counts (the family reads ¼, ½, ¾).
_FRACTION_GLYPHS = ((0.125, "⅛"), (0.25, "¼"), (1 / 3, "⅓"), (0.5, "½"),
                    (2 / 3, "⅔"), (0.75, "¾"), (0.875, "⅞"))
_OZ_PER_G = 1 / 28.3495


def _fmt_count(n: float) -> str:
    """Pretty serving count: 2 -> '2', 2.5 -> '2½', 0.25 -> '¼'."""
    whole = int(n)
    frac = n - whole
    for val, glyph in _FRACTION_GLYPHS:
        if abs(frac - val) < 0.06:
            return f"{whole}{glyph}" if whole else glyph
    return f"{n:.2f}".rstrip("0").rstrip(".")


def entry_serving_text(grams: float, serving_grams, serving_label) -> str:
    """Display line for a logged entry, in US terms.

    When the food knows its serving size, show the count against the
    label's own US serving ('2½ × 4 oz. (112g)', '3 × 2/3 cup (90g)').
    Otherwise fall back to converting the weight to ounces ('10.6 oz').
    """
    if serving_grams and serving_grams > 0 and serving_label:
        n = grams / serving_grams
        if abs(n - 1) < 0.005:
            return serving_label
        return f"{_fmt_count(n)} × {serving_label}"
    oz = f"{grams * _OZ_PER_G:.1f}".rstrip("0").rstrip(".")
    return f"{oz} oz"


def get_goals(db, profile_id: int) -> dict:
    row = db.execute("SELECT * FROM goals WHERE profile_id = ?",
                     (profile_id,)).fetchone()
    return dict(row) if row else {}


# Calories per gram of macro nutrient (Atwater).
KCAL_PER_G = {"protein": 4.0, "carbs": 4.0, "fat": 9.0}


def macro_targets(goals: dict) -> dict:
    """Gram targets per macro for display.

    Goals are captured as percentages of the calorie target; convert with
    Atwater factors. Falls back to legacy gram goals when no % is set.
    """
    cal = goals.get("calorie_target")
    out = {}
    for key, kcal in KCAL_PER_G.items():
        pct = goals.get(f"{key}_pct")
        grams = goals.get(f"{key}_g")
        if pct and cal:
            out[key] = cal * pct / 100.0 / kcal
        elif grams:
            out[key] = grams
        else:
            out[key] = None
    return out


def day_totals(db, profile_id: int, day: str) -> dict:
    row = db.execute(
        """SELECT COALESCE(SUM(kcal),0) kcal,
                  COALESCE(SUM(protein_g),0) protein,
                  COALESCE(SUM(carbs_g),0) carbs,
                  COALESCE(SUM(fat_g),0) fat
           FROM entries
           WHERE profile_id = ? AND date(logged_at) = ? AND deleted_at IS NULL""",
        (profile_id, day)).fetchone()
    return dict(row)


def day_entries(db, profile_id: int, day: str) -> list[dict]:
    rows = db.execute(
        """SELECT e.id, e.meal, e.name_snapshot, e.grams, e.kcal,
                  e.protein_g, e.carbs_g, e.fat_g,
                  COALESCE(f.serving_grams, u.serving_grams) AS serving_grams,
                  COALESCE(f.serving_label, u.serving_label) AS serving_label
           FROM entries e
           LEFT JOIN foods f ON e.food_id = f.id
           LEFT JOIN usda_foods u ON e.usda_fdc_id = u.fdc_id
           WHERE e.profile_id = ? AND date(e.logged_at) = ? AND e.deleted_at IS NULL
           ORDER BY e.logged_at""",
        (profile_id, day)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["serving_text"] = entry_serving_text(d["grams"], d["serving_grams"],
                                               d["serving_label"])
        out.append(d)
    return out


def water_total_oz(db, profile_id: int, day: str) -> float:
    row = db.execute(
        """SELECT COALESCE(SUM(ounces),0) oz FROM water_logs
           WHERE profile_id = ? AND date(logged_at) = ? AND deleted_at IS NULL""",
        (profile_id, day)).fetchone()
    return row["oz"]


def latest_metric(db, profile_id: int, kind: str = "weight"):
    return db.execute(
        """SELECT value, measured_on FROM body_metrics
           WHERE profile_id = ? AND kind = ? AND deleted_at IS NULL
           ORDER BY measured_on DESC, id DESC LIMIT 1""",
        (profile_id, kind)).fetchone()


def custom_foods(db, profile_id: int) -> list[dict]:
    """Foods for the dashboard quick-add list: the profile's own foods plus
    globally shared ones (scanned barcodes). Imported database products
    (usda_branded) are excluded — those belong to search, not this list."""
    # UNION ALL instead of "profile_id = ? OR profile_id IS NULL": the OR
    # defeats idx_foods_user and makes SQLite scan the whole foods table.
    cols = ("id, name, kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,"
            " fat_g_per_100g, serving_grams, serving_label")
    rows = db.execute(
        f"""SELECT {cols} FROM foods
            WHERE source <> 'usda_branded' AND profile_id = ?
            UNION ALL
            SELECT {cols} FROM foods
            WHERE source <> 'usda_branded' AND profile_id IS NULL
            ORDER BY name""",
        (profile_id,)).fetchall()
    return [dict(r) for r in rows]


def pct(value, target) -> int:
    """Percent of target, clamped 0-100 for display bars."""
    if not target:
        return 0
    return max(0, min(100, round(value / target * 100)))


def bmi_info(weight_lb: float | None, height_in: float | None):
    """BMI + WHO-style category, or None when inputs are missing."""
    if not weight_lb or not height_in or height_in <= 0:
        return None
    kg = weight_lb * 0.453592
    m = height_in * 0.0254
    bmi = kg / (m * m)
    if bmi < 18.5:
        category = "Underweight"
    elif bmi < 25:
        category = "Healthy range"
    elif bmi < 30:
        category = "Overweight"
    else:
        category = "Obese"
    return {"bmi": round(bmi, 1), "category": category}


def day_exercise_kcal(db, profile_id: int, day: str) -> float:
    row = db.execute(
        """SELECT COALESCE(SUM(kcal),0) kcal FROM exercises
           WHERE profile_id = ? AND date(logged_at) = ? AND deleted_at IS NULL""",
        (profile_id, day)).fetchone()
    return row["kcal"]


def day_exercises(db, profile_id: int, day: str) -> list[dict]:
    rows = db.execute(
        """SELECT id, name, minutes, kcal FROM exercises
           WHERE profile_id = ? AND date(logged_at) = ? AND deleted_at IS NULL
           ORDER BY logged_at""", (profile_id, day)).fetchall()
    return [dict(r) for r in rows]