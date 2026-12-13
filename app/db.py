"""SQLite database access."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import PROJECT_ROOT

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def init_db(db_path: Path) -> None:
    """Create data dir if needed and apply schema (idempotent)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA_FILE.read_text())
        _run_migrations(conn)


# Additive migrations that can't live in schema.sql because executescript
# re-runs it on every startup (ALTER TABLE ... ADD COLUMN would then fail on
# the second run). Each is applied idempotently.
_MIGRATIONS = [
    # Phase 3: snapshot per-100g nutrition on recipe ingredients so recipes
    # keep working even if the source food row is deleted.
    "ALTER TABLE recipe_ingredients ADD COLUMN kcal_per_100g REAL",
    "ALTER TABLE recipe_ingredients ADD COLUMN protein_g_per_100g REAL",
    "ALTER TABLE recipe_ingredients ADD COLUMN carbs_g_per_100g REAL",
    "ALTER TABLE recipe_ingredients ADD COLUMN fat_g_per_100g REAL",
    # Macro goals as percentages of the daily calorie target (grams columns
    # stay for compatibility; the goals form now captures % splits).
    "ALTER TABLE goals ADD COLUMN protein_pct REAL",
    "ALTER TABLE goals ADD COLUMN carbs_pct REAL",
    "ALTER TABLE goals ADD COLUMN fat_pct REAL",
    # Recipes are searchable foods: an entry logged from a recipe links to it
    # (nutrition stays snapshot-based, so the log survives recipe deletion).
    "ALTER TABLE entries ADD COLUMN recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL",
]


def _run_migrations(conn: sqlite3.Connection) -> None:
    for sql in _MIGRATIONS:
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass  # column already exists


@contextmanager
def get_db(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()