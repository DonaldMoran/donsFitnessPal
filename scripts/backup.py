#!/usr/bin/env python3
"""Back up donsFitnessPal to a single timestamped archive.

Usage:
    .venv/bin/python scripts/backup.py            # -> backups/donsfitnesspal-<ts>.tar.gz
    .venv/bin/python scripts/backup.py out.tar.gz # explicit output path
    .venv/bin/python scripts/backup.py --keep 5   # prune old backups in backups/

Contents:
    - app.db            consistent SQLite snapshot (safe while the app is running),
                        including the USDA reference tables — a restore is fully
                        self-contained. (They can also be rebuilt any time with
                        `scripts/import_usda.py`.)
    - config.yaml       (+ config.local.yaml when present)
    - custom_foods.json human-readable export of custom / label-photo / scanned foods
    - manifest.json     metadata (when, row counts)
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402

TABLES_FOR_COUNTS = ["profiles", "foods", "entries", "recipes", "exercises",
                     "body_metrics", "water_logs"]


def main() -> int:
    argv = sys.argv[1:]
    args, keep = [], None
    i = 0
    while i < len(argv):
        if argv[i] == "--keep":
            keep = int(argv[i + 1])
            i += 2
        else:
            args.append(argv[i])
            i += 1

    cfg = load_config()
    db_path = (ROOT / cfg.database.path).resolve()
    if not db_path.exists():
        print(f"error: database not found at {db_path} — nothing to back up.", file=sys.stderr)
        return 1

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    if args:
        out_path = Path(args[0]).expanduser().resolve()
        if out_path.is_dir():
            out_path = out_path / f"donsfitnesspal-{ts}.tar.gz"
    else:
        out_dir = ROOT / "backups"
        out_dir.mkdir(exist_ok=True)
        out_path = out_dir / f"donsfitnesspal-{ts}.tar.gz"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Consistent snapshot via the backup API — works even while the app runs.
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        snap = tmp / "app.db"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(snap)
        with dst:
            src.backup(dst)
        src.close()

        counts = {}
        conn = sqlite3.connect(snap)
        for t in TABLES_FOR_COUNTS:
            counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        conn.close()

        custom = sqlite3.connect(db_path)
        custom.row_factory = sqlite3.Row
        foods = [dict(r) for r in custom.execute(
            "SELECT * FROM foods WHERE source != 'usda_branded' ORDER BY id")]
        custom.close()

        (tmp / "custom_foods.json").write_text(json.dumps(foods, indent=2))
        (tmp / "manifest.json").write_text(json.dumps({
            "app": "donsFitnessPal",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "row_counts": counts,
            "custom_food_count": len(foods),
        }, indent=2))

        # Config files (optional).
        for name in ("config.yaml", "config.local.yaml"):
            p = ROOT / name
            if p.exists():
                (tmp / name).write_bytes(p.read_bytes())

        with tarfile.open(out_path, "w:gz") as tar:
            for f in sorted(tmp.iterdir()):
                tar.add(f, arcname=f.name)

    print(f"Backup written: {out_path}")

    if keep is not None and keep > 0:
        existing = sorted((ROOT / "backups").glob("donsfitnesspal-*.tar.gz"))
        for old in existing[:-keep]:
            old.unlink()
            print(f"pruned old backup: {old}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
