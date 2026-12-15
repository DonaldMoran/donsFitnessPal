#!/usr/bin/env python3
"""One-time migration: convert stored UTC timestamps to local time.

Before the timezone fix, every INSERT relied on SQLite's datetime('now')
DEFAULT, which is UTC, while dashboards compute "today" from the host's
local clock. Evening logs (after ~7pm local) therefore landed on the
next day's date and vanished from that day's dashboard.

The fix makes Python's local clock the single source of truth. This
script converts existing rows so they line up with the new writes.

Idempotent: records a marker in a meta table; re-running is a no-op.

Usage:
    .venv/bin/python scripts/migrate_timestamps_local.py [--dry-run]
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402

MARKER = "timestamps_local_migrated"

# table -> timestamp columns that were stored as UTC before the fix.
# body_metrics.measured_on is intentionally excluded: it is a date string
# written by Python's local clock and was always correct.
TARGETS: dict[str, list[str]] = {
    "profiles": ["created_at"],
    "goals": ["updated_at"],
    "foods": ["created_at", "updated_at"],
    "entries": ["logged_at", "deleted_at"],
    "recipes": ["created_at"],
    "exercises": ["logged_at", "deleted_at"],
    "body_metrics": ["deleted_at"],
    "water_logs": ["logged_at", "deleted_at"],
    "food_corrections": ["updated_at"],
    "coach_messages": ["logged_at", "deleted_at"],
}


def migrate(db_path: Path, dry_run: bool = False) -> int:
    if not db_path.exists():
        print(f"no database at {db_path}; nothing to do")
        return 0

    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE TABLE IF NOT EXISTS meta "
                   "(key TEXT PRIMARY KEY, value TEXT)")
        done = db.execute("SELECT 1 FROM meta WHERE key = ?",
                          (MARKER,)).fetchone()
        if done:
            print("migration already applied; nothing to do")
            return 0

        total = 0
        for table, cols in TARGETS.items():
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            if not exists:
                continue
            have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
            for col in cols:
                if col not in have:
                    print(f"  {table}.{col}: column missing, skipped")
                    continue
                cur = db.execute(
                    f"UPDATE {table} SET {col} = datetime({col}, 'localtime') "
                    f"WHERE {col} IS NOT NULL")
                if cur.rowcount:
                    print(f"  {table}.{col}: {cur.rowcount} rows")
                    total += cur.rowcount

        if dry_run:
            db.rollback()
            print(f"dry run: would migrate {total} timestamps")
        else:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, datetime('now', 'localtime'))",
                (MARKER,))
            db.commit()
            print(f"migrated {total} timestamps to local time")
        return total
    finally:
        db.close()


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    cfg = load_config()
    migrate(Path(cfg.db_path), dry_run=dry_run)


if __name__ == "__main__":
    main()
