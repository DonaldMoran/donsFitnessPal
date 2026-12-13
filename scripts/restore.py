#!/usr/bin/env python3
"""Restore donsFitnessPal from a backup archive created by scripts/backup.py.

Usage:
    .venv/bin/python scripts/restore.py backups/donsfitnesspal-<ts>.tar.gz [--yes]

What it does:
    1. Refuses to run while the app appears to be running (stop it first).
    2. Keeps a safety copy of the current database as data/app.db.pre-restore-<ts>.
    3. Replaces data/app.db with the snapshot from the archive.
    4. Restores config.yaml / config.local.yaml if present in the archive.
    5. Imports any custom foods from custom_foods.json that don't exist yet
       (matched per profile by name + brand), so restoring is safe even on a
       different install.

The database schema is re-applied automatically on next startup, so backups
taken with an older app version are fine.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402


def fail(msg: str):
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    argv = sys.argv[1:]
    assume_yes = "--yes" in argv or "-y" in argv
    args = [a for a in argv if not a.startswith("-")]
    if not args:
        fail("usage: scripts/restore.py <backup.tar.gz> [--yes]")
    archive = Path(args[0]).expanduser().resolve()
    if not archive.is_file():
        fail(f"archive not found: {archive}")

    cfg = load_config()
    db_path = (ROOT / cfg.database.path).resolve()

    # Refuse while the app is running: replacing the DB under a live server
    # corrupts its view of the data.
    import socket
    for port in {cfg.server.port, 8000}:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                fail(f"something is listening on port {port} — stop the app "
                     f"(and any test server) first, then re-run restore.")
    if db_path.exists():
        try:
            probe = sqlite3.connect(db_path, timeout=1)
            probe.execute("BEGIN IMMEDIATE")
            probe.execute("ROLLBACK")
            probe.close()
        except sqlite3.OperationalError as e:
            fail(f"{db_path} is locked — stop the app first, then re-run restore. ({e})")

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
        if "app.db" not in names:
            fail(f"{archive} does not contain app.db — not a donsFitnessPal backup?")
        with tempfile.TemporaryDirectory() as tmp:
            tar.extractall(tmp, filter="data")
            tmp = Path(tmp)

            # 1. Safety copy of the current database.
            if db_path.exists():
                safety = db_path.with_name(f"app.db.pre-restore-{ts}")
                shutil.copy2(db_path, safety)
                print(f"safety copy of current DB -> {safety}")

            # 2. Replace the database (drop stale WAL/SHM so they can't corrupt it).
            db_path.parent.mkdir(parents=True, exist_ok=True)
            for suffix in ("-wal", "-shm"):
                p = Path(str(db_path) + suffix)
                if p.exists():
                    p.unlink()
            shutil.copy2(tmp / "app.db", db_path)
            print(f"restored database -> {db_path}")

            # 3. Config files.
            for name in ("config.yaml", "config.local.yaml"):
                if (tmp / name).exists():
                    shutil.copy2(tmp / name, ROOT / name)
                    print(f"restored {name}")

            # 4. Import missing custom foods from the human-readable export.
            foods_json = tmp / "custom_foods.json"
            if foods_json.exists():
                foods = json.loads(foods_json.read_text())
                imported = _import_custom_foods(db_path, foods)
                print(f"custom foods: {imported} new, {len(foods) - imported} already present")

    if not assume_yes:
        answer = input("\nRestore complete. Start the app now? [Y/n] ").strip().lower()
        if answer in ("n", "no"):
            print("Done. Start it later with ./run.sh")
    else:
        print("\nDone. Start the app with ./run.sh")
    return 0


def _import_custom_foods(db_path: Path, foods: list[dict]) -> int:
    """Insert foods that aren't already present (match: profile slug + name + brand)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        slug_to_pid = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM profiles")}
        cols = ["profile_id", "name", "brand", "source", "barcode",
                "kcal_per_100g", "protein_g_per_100g", "carbs_g_per_100g",
                "fat_g_per_100g", "fiber_g_per_100g", "sugar_g_per_100g",
                "sodium_mg_per_100g", "serving_grams", "serving_label"]
        imported = 0
        for f in foods:
            # Map the backup's profile_id to this install's slug.
            pid = f.get("profile_id")
            if pid is not None:
                row = conn.execute("SELECT slug FROM profiles WHERE id = ?", (pid,)).fetchone()
                pid = slug_to_pid.get(row["slug"]) if row else None
            existing_name = (f.get("name") or "").strip().lower()
            existing_brand = (f.get("brand") or "").strip().lower()
            dup = conn.execute(
                "SELECT 1 FROM foods WHERE IFNULL(profile_id, -1) = IFNULL(?, -1) "
                "AND lower(name) = ? AND IFNULL(lower(brand), '') = ?",
                (pid, existing_name, existing_brand)).fetchone()
            if dup:
                continue
            conn.execute(
                f"INSERT INTO foods ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(f.get(c) for c in cols))
            imported += 1
        conn.commit()
        return imported
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
