"""Mutation routes: log/delete entries, water, weight."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .config import AppConfig
from .db import get_db
from .helpers import (MEALS, MAX_ENTRY_GRAMS, MAX_ENTRY_KCAL, get_profile,
                      now_local, servings_label)
from .units import to_grams

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None


def _stamp(view_date: str) -> str:
    """now_local() with the date swapped for the viewed day (time kept)."""
    now = now_local()
    if view_date == now[:10]:
        return now
    return f"{view_date} {now[11:]}"


def _resolve_date(raw: str) -> str:
    """Validated viewed date, or today's date when blank/garbage."""
    from .routes_pages import parse_view_date
    return parse_view_date(raw) or now_local()[:10]


def _dashboard(request: Request, slug: str, toast: str = "",
               warning: str = "", undo_id: int | None = None,
               undo_ids: list[int] | None = None, undo_target: str = "",
               review: str = "", status_code: int = 200,
               date: str = ""):
    from .routes_pages import _dashboard_ctx
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return templates.TemplateResponse(
                request, "index.html", {"profiles": []}, status_code=404)
        ctx = _dashboard_ctx(db, profile, slug, date=date)
        ctx["toast"] = toast
        ctx["warning"] = warning
        ctx["undo_id"] = undo_id
        ctx["undo_ids"] = undo_ids
        ctx["undo_target"] = undo_target or slug
        ctx["review"] = review
    return templates.TemplateResponse(request, "profile.html", ctx,
                                      status_code=status_code)


@router.post("/{slug}/entry", response_class=HTMLResponse)
async def add_entry(request: Request, slug: str,
                    meal: str = Form(...),
                    kind: str = Form("custom"),
                    food_id: int = Form(0),
                    qty: str | None = Form(None),  # lenient: blank/garbage -> 0
                    unit: str = Form("g"),
                    # new-food fields (used when food_id == 0). Numbers are
                    # strings because blank optional inputs submit as "".
                    new_name: str = Form(""),
                    new_kcal: str = Form(""),
                    new_protein: str = Form(""),
                    new_carbs: str = Form(""),
                    new_fat: str = Form(""),
                    new_serving_g: str = Form(""),
                    confirm: int = Form(0),
                    date: str = Form("")):
    """Log a food, or an ad-hoc new food.

    kind selects where food_id lives: 'usda' -> usda_foods (fdc_id),
    anything else -> the profile's foods table. unit='serving' treats qty
    as the number of servings (fractions allowed) and scales the food's
    own serving size accordingly. date stamps the entry onto the day the
    user is viewing (blank -> today).
    """
    if meal not in MEALS:
        meal = "snack"
    view_date = _resolve_date(date)

    def _num(raw) -> float:
        """Lenient parse: blank/garbage optional numeric inputs -> 0."""
        try:
            return float(str(raw or "").strip())
        except ValueError:
            return 0.0

    qty_n = _num(qty)

    def _weight_label() -> tuple[float, str] | None:
        """grams + display label for qty/unit, or None on bad unit."""
        try:
            grams = round(to_grams(qty_n, unit), 1)
        except ValueError:
            return None
        if grams <= 0:
            return None
        label = f"{qty_n:g} {unit}" if unit != "g" else f"{qty_n:g} g"
        return grams, label

    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404, date=date)
        pid = profile["id"]

        food_id_col, usda_fdc_id, recipe_id = food_id, None, None

        if food_id:
            from .food_search import get_by_id
            food = get_by_id(db, kind, food_id)
            if food is None:
                return _dashboard(request, slug, warning="Food not found.",
                                  date=date)
            if unit == "serving":
                # qty is the number of servings (fractions allowed); 0/blank
                # falls back to a single serving.
                per = food.get("serving_grams") or 100.0
                n = qty_n if qty_n > 0 else 1.0
                grams = per if n == 1 else round(per * n, 1)
                label = ((food.get("serving_label") or f"{grams:g} g")
                         if n == 1 else servings_label(n))
            else:
                resolved = _weight_label()
                if resolved is None:
                    return _dashboard(
                        request, slug, date=date,
                        warning=(f"Unknown unit '{unit}'."
                                 if unit not in ("g", "oz", "lb", "kg")
                                 else "Quantity must be positive."))
                grams, label = resolved
            factor = grams / 100.0
            kcal = (food["kcal_per_100g"] or 0) * factor
            protein = (food["protein_g_per_100g"] or 0) * factor
            carbs = (food["carbs_g_per_100g"] or 0) * factor
            fat = (food["fat_g_per_100g"] or 0) * factor
            name = food["name"]
            if kind == "usda":
                # USDA rows have no foods.id — snapshot the fdc id instead.
                food_id_col, usda_fdc_id = None, food_id
            elif kind == "recipe":
                # Recipes aren't foods rows — link the entry to the recipe so
                # it can be traced (and cleaned up) with it. Nutrition stays
                # snapshot-based, so the log survives recipe deletion.
                food_id_col, recipe_id = None, food_id
        else:
            # Create an ad-hoc custom food from the inline form.
            new_kcal = _num(new_kcal)
            new_protein = _num(new_protein)
            new_carbs = _num(new_carbs)
            new_fat = _num(new_fat)
            new_serving_g = _num(new_serving_g)
            if not new_name.strip():
                return _dashboard(request, slug, date=date,
                                  warning="Pick a food or give the new one a name.")
            if new_serving_g <= 0 and new_kcal <= 0:
                return _dashboard(request, slug, date=date,
                                  warning="Add calories for the new food.")
            if unit == "serving":
                if new_serving_g <= 0:
                    return _dashboard(request, slug, date=date,
                                      warning="Add a serving size (g) for the new food.")
                n = qty_n if qty_n > 0 else 1.0
                grams = new_serving_g if n == 1 else round(new_serving_g * n, 1)
                label = "1 serving" if n == 1 else servings_label(n)
            else:
                resolved = _weight_label()
                if resolved is None:
                    return _dashboard(
                        request, slug, date=date,
                        warning=(f"Unknown unit '{unit}'."
                                 if unit not in ("g", "oz", "lb", "kg")
                                 else "Quantity must be positive."))
                grams, label = resolved
            serving_g = new_serving_g if new_serving_g > 0 else grams
            per100 = 100.0 / serving_g
            kcal = new_kcal * (grams / serving_g)
            protein = new_protein * (grams / serving_g)
            carbs = new_carbs * (grams / serving_g)
            fat = new_fat * (grams / serving_g)
            name = new_name.strip()
            ts = now_local()
            cur = db.execute(
                """INSERT INTO foods (profile_id, name, source,
                       kcal_per_100g, protein_g_per_100g, carbs_g_per_100g,
                       fat_g_per_100g, serving_grams, created_at, updated_at)
                   VALUES (?, ?, 'custom', ?, ?, ?, ?, ?, ?, ?)""",
                (pid, name, new_kcal * per100, new_protein * per100,
                 new_carbs * per100, new_fat * per100, serving_g, ts, ts))
            food_id_col = cur.lastrowid

        # ---- Plausibility guardrail: warn, never block ----
        suspicious = kcal > MAX_ENTRY_KCAL or grams > MAX_ENTRY_GRAMS
        if suspicious and not confirm:
            return _confirm_page(
                request, slug, meal=meal, kind=kind, food_id=food_id,
                qty=qty or "", unit=unit,
                new_name=new_name, new_kcal=new_kcal, new_protein=new_protein,
                new_carbs=new_carbs, new_fat=new_fat,
                new_serving_g=new_serving_g, kcal=kcal, grams=grams, name=name,
                date=view_date)

        db.execute(
            """INSERT INTO entries (profile_id, meal, food_id, usda_fdc_id,
                   recipe_id, name_snapshot, grams, kcal, protein_g, carbs_g,
                   fat_g, logged_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, meal, food_id_col, usda_fdc_id, recipe_id, name, grams,
             round(kcal, 1), round(protein, 1), round(carbs, 1),
             round(fat, 1), _stamp(view_date)))
    msg = f"Logged {name} ({label})"
    if view_date != now_local()[:10]:
        d = datetime.strptime(view_date, "%Y-%m-%d")
        msg += f" for {d:%b} {d.day}"
    return _dashboard(request, slug, toast=msg, date=date)


def _confirm_page(request: Request, slug: str, **kw):
    """Interstitial 'log it anyway?' page for suspicious entries."""
    from html import escape
    hidden = "".join(
        f'<input type="hidden" name="{k}" value="{escape(str(v), quote=True)}">'
        for k, v in kw.items() if k not in ("kcal", "grams", "name"))
    back_date = kw.get("date") or ""
    back_href = f"/p/{slug}?date={back_date}" if back_date else f"/p/{slug}"
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 min-h-screen flex items-center justify-center p-4">
<div class="max-w-md w-full bg-white rounded-xl shadow p-6 space-y-4">
  <h1 class="text-xl font-bold">Double-check this?</h1>
  <p class="text-gray-600">{kw['kcal']:,.0f} Calories ({kw['grams']:g} g) of
     <b>{escape(str(kw['name']))}</b> is a lot for one entry.</p>
  <form method="post" action="/p/{slug}/entry" class="space-y-3">{hidden}
    <input type="hidden" name="confirm" value="1">
    <button class="w-full bg-accent text-white rounded-lg py-3 font-semibold">
      Yes, log it</button>
  </form>
  <a href="{back_href}" class="block text-center text-gray-500 hover:underline">
    No, take me back</a>
</div></body></html>"""
    return HTMLResponse(html)


@router.post("/{slug}/entry/{entry_id}/delete", response_class=HTMLResponse)
async def delete_entry(request: Request, slug: str, entry_id: int,
                       date: str = Form("")):
    with get_db(config.db_path) as db:
        row = db.execute(
            "SELECT name_snapshot FROM entries WHERE id = ? AND profile_id = "
            "(SELECT id FROM profiles WHERE slug = ?)",
            (entry_id, slug)).fetchone()
        if row is None:
            return _dashboard(request, slug, status_code=404, date=date)
        name = row["name_snapshot"]
        db.execute("UPDATE entries SET deleted_at = "
                   "datetime('now', 'localtime') WHERE id = ?",
                   (entry_id,))
    return _dashboard(request, slug, toast=f"Deleted {name}",
                      undo_id=entry_id, date=date)


@router.post("/{slug}/entry/{entry_id}/restore", response_class=HTMLResponse)
async def restore_entry(request: Request, slug: str, entry_id: int,
                        date: str = Form("")):
    with get_db(config.db_path) as db:
        db.execute("""UPDATE entries SET deleted_at = NULL WHERE id = ? AND
                      profile_id = (SELECT id FROM profiles WHERE slug = ?)""",
                   (entry_id, slug))
    return _dashboard(request, slug, toast="Restored", date=date)


@router.post("/{slug}/copy", response_class=HTMLResponse)
async def copy_entries(request: Request, slug: str,
                       mode: str = Form("meal"),
                       meal: str = Form(""),
                       entry_id: str = Form("0"),
                       target: str = Form("date"),
                       target_meal: str = Form(""),
                       target_date: str = Form(""),
                       days: str = Form("1"),
                       weekdays: str = Form("0"),
                       target_profile: str = Form(""),
                       date: str = Form("")):
    """Duplicate logged entries.

    mode: 'entry' (one row), 'meal' (one meal on the viewed day), or 'day'
    (all of the viewed day). target: 'same_day' (the viewed day), 'date'
    (target_date), or 'repeat' (target_date + the next `days` days, capped
    at 31, optionally weekdays only). Copies keep the original time-of-day
    and can land in another meal and/or another profile. Deleted source
    rows are never copied.
    """
    view_date = _resolve_date(date)
    # Lenient parsing — blank/garbage form fields must never 422.
    try:
        entry_id_n = int(str(entry_id).strip())
    except ValueError:
        entry_id_n = 0
    try:
        days_n = max(1, min(int(str(days).strip()), 31))
    except ValueError:
        days_n = 1
    only_weekdays = str(weekdays).strip() in ("1", "true", "on")
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404, date=date)
        pid = profile["id"]

        # Destination profile (cross-profile copy); refs stay as-is since
        # entries.food_id etc. are write-only snapshots.
        dest_pid, dest_name = pid, profile["name"]
        if target_profile and target_profile != slug:
            dest = get_profile(db, target_profile)
            if dest is None:
                return _dashboard(request, slug, date=date,
                                  warning="That profile doesn't exist.")
            dest_pid, dest_name = dest["id"], dest["name"]

        # ---- Source rows (the day being viewed) ----
        if mode == "entry":
            rows = db.execute(
                """SELECT * FROM entries WHERE id = ? AND profile_id = ?
                   AND deleted_at IS NULL""", (entry_id_n, pid)).fetchall()
        elif mode == "day":
            rows = db.execute(
                """SELECT * FROM entries WHERE profile_id = ?
                   AND date(logged_at) = ? AND deleted_at IS NULL
                   ORDER BY logged_at""", (pid, view_date)).fetchall()
        else:
            if meal not in MEALS:
                return _dashboard(request, slug, date=date,
                                  warning="Unknown meal.")
            rows = db.execute(
                """SELECT * FROM entries WHERE profile_id = ? AND meal = ?
                   AND date(logged_at) = ? AND deleted_at IS NULL
                   ORDER BY logged_at""", (pid, meal, view_date)).fetchall()
        if not rows:
            return _dashboard(request, slug, date=date,
                              warning="Nothing to copy — no entries there yet.")

        dest_meal = target_meal if target_meal in MEALS else ""

        # ---- Target dates ----
        if target == "same_day":
            dates = [view_date]
        else:
            try:
                start = datetime.strptime(target_date.strip(), "%Y-%m-%d")
            except ValueError:
                return _dashboard(request, slug, date=date,
                                  warning="Pick a valid date.")
            n = days_n if target == "repeat" else 1
            dates = []
            for i in range(n):
                d = start + timedelta(days=i)
                if only_weekdays and d.weekday() >= 5:  # skip Sat/Sun
                    continue
                dates.append(d.strftime("%Y-%m-%d"))
            if not dates:
                return _dashboard(request, slug, date=date,
                                  warning="No weekdays in that range.")

        # ---- Insert copies: keep time-of-day, swap the date ----
        ids = []
        for date_str in dates:
            for r in rows:
                m = r["meal"] if (mode == "day" or not dest_meal) else dest_meal
                parts = r["logged_at"].split(" ", 1)
                clock = parts[1] if len(parts) == 2 else "12:00:00"
                cur = db.execute(
                    """INSERT INTO entries (profile_id, meal, food_id,
                           usda_fdc_id, off_product_id, recipe_id, name_snapshot,
                           grams, kcal, protein_g, carbs_g, fat_g, logged_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (dest_pid, m, r["food_id"], r["usda_fdc_id"],
                     r["off_product_id"], r["recipe_id"], r["name_snapshot"],
                     r["grams"], r["kcal"], r["protein_g"], r["carbs_g"],
                     r["fat_g"], f"{date_str} {clock}"))
                ids.append(cur.lastrowid)

        # ---- Toast summary ----
        if target == "same_day":
            when = ("today" if view_date == now_local()[:10]
                    else f"on {datetime.strptime(view_date, '%Y-%m-%d'):%b} "
                         f"{datetime.strptime(view_date, '%Y-%m-%d').day}")
        elif len(dates) == 1:
            d = datetime.strptime(dates[0], "%Y-%m-%d")
            when = f"on {d:%b} {d.day}"
        else:
            when = f"over {len(dates)} days"
        src = (rows[0]["name_snapshot"] if mode == "entry"
               else meal if mode == "meal" else "the whole day")
        if mode != "day" and dest_meal:
            src = f"{src} → {dest_meal}"
        n = len(ids)
        toast = f"Copied {src} · {n} {'entry' if n == 1 else 'entries'} {when}"
        if dest_pid != pid:
            toast += f" to {dest_name}"
    return _dashboard(request, slug, toast=toast, undo_ids=ids,
                      undo_target=slug if dest_pid == pid else target_profile,
                      date=date)


@router.post("/{slug}/copy/undo", response_class=HTMLResponse)
async def undo_copy(request: Request, slug: str,
                    ids: str = Form(""), target: str = Form(""),
                    date: str = Form("")):
    """Soft-delete exactly the rows a copy inserted."""
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404, date=date)
        dest = get_profile(db, target) if target else profile
        if id_list and dest is not None:
            marks = ",".join("?" * len(id_list))
            db.execute(
                f"""UPDATE entries SET deleted_at = datetime('now', 'localtime')
                    WHERE id IN ({marks}) AND profile_id = ?""",
                (*id_list, dest["id"]))
    return _dashboard(request, slug, toast="Copy undone", date=date)


@router.post("/{slug}/water", response_class=HTMLResponse)
async def add_water(request: Request, slug: str, ounces: float = Form(...),
                    date: str = Form("")):
    if ounces <= 0:
        return _dashboard(request, slug, warning="Enter a positive amount.",
                          date=date)
    view_date = _resolve_date(date)
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        db.execute("INSERT INTO water_logs (profile_id, ounces, logged_at) "
                   "VALUES (?, ?, ?)", (pid, ounces, _stamp(view_date)))
    msg = f"+{ounces:g} oz water"
    if view_date != now_local()[:10]:
        d = datetime.strptime(view_date, "%Y-%m-%d")
        msg += f" on {d:%b} {d.day}"
    return _dashboard(request, slug, toast=msg, date=date)


@router.post("/{slug}/water/undo", response_class=HTMLResponse)
async def undo_water(request: Request, slug: str, date: str = Form("")):
    """Soft-delete the latest water log — scoped to the day being viewed."""
    view_date = _resolve_date(date)
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        row = db.execute(
            """SELECT id FROM water_logs WHERE profile_id = ?
               AND deleted_at IS NULL AND date(logged_at) = ?
               ORDER BY logged_at DESC, id DESC LIMIT 1""",
            (pid, view_date)).fetchone()
        if row:
            db.execute("UPDATE water_logs SET deleted_at = "
                       "datetime('now', 'localtime') WHERE id = ?",
                       (row["id"],))
    return _dashboard(request, slug, toast="Removed last water entry",
                      date=date)


@router.post("/{slug}/weight", response_class=HTMLResponse)
async def add_weight(request: Request, slug: str, value: float = Form(...),
                     date: str = Form("")):
    if value <= 0 or value > 1500:
        return _dashboard(request, slug, date=date,
                          warning="That weight doesn't look right — check the number.")
    view_date = _resolve_date(date)
    with get_db(config.db_path) as db:
        pid = get_profile(db, slug)["id"]
        db.execute(
            """INSERT INTO body_metrics (profile_id, kind, value, measured_on)
               VALUES (?, 'weight', ?, ?)""", (pid, value, view_date))
    msg = f"Weight logged: {value:g} lb"
    if view_date != now_local()[:10]:
        d = datetime.strptime(view_date, "%Y-%m-%d")
        msg += f" for {d:%b} {d.day}"
    return _dashboard(request, slug, toast=msg, date=date)