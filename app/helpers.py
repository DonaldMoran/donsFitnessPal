"""Shared query helpers for profile routes."""
from __future__ import annotations

import sqlite3

MEALS = ["breakfast", "lunch", "dinner", "snack"]

# Sanity thresholds (per-entry). Warnings only — never blocks.
MAX_ENTRY_KCAL = 1500.0
MAX_ENTRY_GRAMS = 1500.0


def get_profile(db: sqlite3.Connection, slug: str):
    return db.execute("SELECT * FROM profiles WHERE slug = ?", (slug,)).fetchone()


def get_goals(db, profile_id: int) -> dict:
    row = db.execute("SELECT * FROM goals WHERE profile_id = ?",
                     (profile_id,)).fetchone()
    return dict(row) if row else {}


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
        """SELECT id, meal, name_snapshot, grams, kcal, protein_g, carbs_g, fat_g
           FROM entries
           WHERE profile_id = ? AND date(logged_at) = ? AND deleted_at IS NULL
           ORDER BY logged_at""",
        (profile_id, day)).fetchall()
    return [dict(r) for r in rows]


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
    rows = db.execute(
        """SELECT id, name, kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                  fat_g_per_100g, serving_grams, serving_label
           FROM foods WHERE profile_id = ? OR profile_id IS NULL
           ORDER BY name""",
        (profile_id,)).fetchall()
    return [dict(r) for r in rows]


def pct(value, target) -> int:
    """Percent of target, clamped 0-100 for display bars."""
    if not target:
        return 0
    return max(0, min(100, round(value / target * 100)))