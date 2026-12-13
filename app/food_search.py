"""Unified food search across local USDA data and custom/branded foods.

Every result is a plain dict with a consistent shape so templates and the
LLM confirm-step can treat them identically:

    {kind, id, name, brand, kcal_per_100g, protein_g_per_100g,
     carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label}

kind: 'usda' | 'custom' | 'branded'
"""
from __future__ import annotations

import sqlite3

# Words users type that shouldn't drive matching ("chicken breast, sliced").
_STOP = {"the", "a", "an", "of", "and", "with", "some"}


def _norm(name: str) -> str:
    return " ".join(w for w in name.lower().split() if w not in _STOP)


def search(db: sqlite3.Connection, query: str, limit: int = 10) -> list[dict]:
    """Case-insensitive substring match with sensible ranking.

    Order: the user's own foods (custom, label-photo saves, scanned
    barcodes) first. Then USDA whole foods before
    branded products only when the single word names a real USDA food ("egg",
    "milk"); a word with no USDA food starting with it ("nutella", "oreo") or
    a multi-word phrase ("chicken breast") reads like a brand lookup, so
    branded products come first there.

    Within USDA, descriptions use SR-style "Head, modifier, ..." naming, so a
    row whose leading segment equals the query ("Egg, whole, raw, fresh")
    outranks incidental contains-matches ("Egg burrito").
    """
    q = _norm(query).strip()
    if not q:
        return []
    like = f"%{q}%"
    custom: list[dict] = []
    branded: list[dict] = []
    usda: list[dict] = []

    # Everything the user saved themselves comes first: ad-hoc customs,
    # label-photo saves, and scanned barcodes (same model as the quick-add
    # list — only imported 'usda_branded' rows are excluded). Matching just
    # 'custom' once made label-scan foods invisible to the typeahead.
    for r in db.execute(
            """SELECT id, name, brand, kcal_per_100g, protein_g_per_100g,
                      carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label
               FROM foods WHERE source <> 'usda_branded'
                 AND name LIKE ? COLLATE NOCASE
               ORDER BY LENGTH(name) LIMIT ?""", (like, limit)):
        d = dict(r)
        d["kind"] = "custom"
        custom.append(d)

    for r in db.execute(
            """SELECT id, name, brand, kcal_per_100g, protein_g_per_100g,
                      carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label
               FROM foods WHERE source = 'usda_branded'
                 AND name LIKE ? COLLATE NOCASE
               ORDER BY (name LIKE ?) DESC, LENGTH(name)
               LIMIT ?""", (like, f"{q}%", limit)):
        d = dict(r)
        d["kind"] = "branded"
        branded.append(d)

    # Leading segment of the description == query wins ("Egg, whole, raw,
    # fresh"), then vague "NFS" survey codes sink, then prefix, then shortest
    # name. Rows without calorie data are dropped — they can't be logged.
    # (INSTR finds the first comma; ||',' guards no-comma rows.)
    for r in db.execute(
            """SELECT fdc_id, description, kcal_per_100g, protein_g_per_100g,
                       carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label
               FROM usda_foods
               WHERE description LIKE ? COLLATE NOCASE AND kcal_per_100g IS NOT NULL
               ORDER BY (LOWER(SUBSTR(description, 1,
                           INSTR(description || ',', ',') - 1)) = ?) DESC,
                        (description LIKE '%NFS%') ASC,
                        (description LIKE ?) DESC,
                        LENGTH(description)
               LIMIT ?""", (like, q, f"{q}%", limit)):
        d = dict(r)
        d["name"] = d.pop("description")
        d.update(kind="usda", id=d.pop("fdc_id"), brand=None)
        usda.append(d)

    # USDA goes first only for a single-word query that names a real USDA
    # food ("egg", "milk", "banana"). Everything else — multi-word product
    # phrases ("chicken breast") and single words with no USDA food whose
    # name starts with them ("nutella", "oreo") — reads like a brand lookup,
    # so branded products come first.
    has_leading = db.execute(
            """SELECT 1 FROM usda_foods
               WHERE LOWER(SUBSTR(description, 1,
                         INSTR(description || ',', ',') - 1)) = ?
                 AND kcal_per_100g IS NOT NULL LIMIT 1""", (q,)).fetchone()
    if len(q.split()) == 1 and has_leading:
        ordered = custom + usda + branded
    else:
        ordered = custom + branded + usda
    return ordered[:limit]


def get_by_id(db: sqlite3.Connection, kind: str, food_id: int) -> dict | None:
    """Fetch one food by (kind, id) — used by the confirm-and-log step."""
    if kind == "usda":
        row = db.execute(
            """SELECT fdc_id AS id, description AS name, NULL AS brand,
                      'usda' AS source, kcal_per_100g, protein_g_per_100g,
                      carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label
               FROM usda_foods WHERE fdc_id = ?""", (food_id,)).fetchone()
    else:
        row = db.execute(
            """SELECT id, name, brand, source, kcal_per_100g, protein_g_per_100g,
                      carbs_g_per_100g, fat_g_per_100g, serving_grams, serving_label
               FROM foods WHERE id = ?""", (food_id,)).fetchone()
    return dict(row) if row else None