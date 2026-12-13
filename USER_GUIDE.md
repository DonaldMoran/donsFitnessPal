# donsFitnessPal — User Guide

A self-hosted tracker for the whole family: log food by typing, scanning, or
just saying what you ate. No accounts, no passwords, no ads — your data never
leaves your network.

- **Part 1** is for everyone who uses the app.
- **Part 2** is for whoever runs it (technical setup, backups, remote access).

---

# Part 1 — Using the app

## Who's logging?

Open the app and pick your name. Every person gets their own page with their
own food log, goals, weight, and charts — nothing is shared or mixed up.

**Skip the picker:** bookmark your own page directly.

| Person | Bookmark |
|--------|----------|
| Dad | `http://YOUR_SERVER:8000/p/dad` |
| Mom | `http://YOUR_SERVER:8000/p/mom` |
| Kid | `http://YOUR_SERVER:8000/p/kid` |

(Add, rename, or delete profiles right in the app — see Part 2.)

## The dashboard

Your page shows:

- A **progress ring** — calories left today vs. your goal, plus protein /
  carbs / fat bars and a pie chart of today's macro split.
- **Meals** — breakfast, lunch, dinner, snack. The meal you're most likely
  eating right now is highlighted, and each has a **+ Add food** button.
- **Water** and **weight** widgets.
- Links to **AI entry**, **Scan**, **Trends**, and **Goals** at the top, and
  cards for **Exercise**, **Recipes**, **Settings**, and **Weight plan**.

Everything updates instantly without a page reload.

## Logging food

Three ways, pick whichever is fastest:

1. **AI entry** (the fast way) — tap *AI entry* and type what you ate in
   plain language: *"big mac from mcdonalds and a medium latte"* or
   *"half a pepperoni pizza, two cookies"*. The app looks up real nutrition
   data (the AI never invents numbers), shows you a **confirmation card**
   with everything it understood, and logs it only when you tap log.
   Wrong? Fix the amount or swap the food on that screen before confirming.
   It understands natural amounts — "6 oz", "a cup of rice", "two eggs".
2. **Scan** — see below.
3. **Quick add** — under any meal on your page, tap **+ Add food** to pick
   one of your saved foods (or create a new one inline) and enter the amount
   in g, oz, or lb. Everything is stored in grams behind the scenes, so
   mixed units add up correctly.

**Mistakes are cheap.** Every logged item has a remove button (one tap), and
removing shows an **undo** toast for a few seconds. AI entries and scanned
labels always show a review screen before anything is saved.

## Scanning

- **Barcode** — tap *Scan*, point the camera at the barcode. US products are
  matched against the USDA branded-food database; anything else falls back to
  Open Food Facts. Pick the serving size and log.
- **Nutrition label photo** — snap a photo of the facts panel. The local AI
  reads the numbers, then shows you a **"Check these numbers"** review page.
  Edit anything that looks off, and it's saved as one of your custom foods —
  handy for products you buy repeatedly.

## Water & weight

- **Water** — tap **+8**, **+12**, or **+24** oz; "undo last" removes the most
  recent entry.
- **Weight** — enter today's weight in lb from the dashboard. History feeds
  the Trends charts and the weight planner.

## Recipes

Cooked something family-sized? Create a recipe once:

1. Open **Recipes** and fill in the **New recipe** form: a name and the
   number of servings.
2. Add ingredients by searching foods and entering amounts (it sums
   calories/macros per serving automatically).
3. To log it, hit **Log 1 serving** on the recipe and pick the meal — tap
   again for each serving you had.

## Exercise

Log workouts under **Exercise**: pick an activity (a built-in list suggests
calories as you type), enter minutes, and accept or override the estimate.
Your dashboard shows today's total under "Exercise burned" — it's
informational; the calorie ring tracks what you eat, not what you burn.

## Goals

Under **Goals**, set your daily calorie target, then split it into percentages
for protein, carbs, and fat (e.g. 30% protein). The dashboard converts the
percentages back to grams — 30% of 1,500 Cal is 112 g protein. There are no
artificial limits; set whatever your doctor or coach says. The dashboard ring
and bars update to match.

## Trends

**Trends** shows three charts:

- **Weight** over time.
- **Calories vs. goal** for the last 30 days.
- **Macro breakdown** for the last 30 days.

## Weight plan

The **Weight plan** page projects where your weight is heading over 30, 90,
180, or 365 days. It uses a real metabolic model (Mifflin-St Jeor + your
activity level), not the naive "3,500 calories = 1 pound" shortcut. If you've
set a daily calorie goal, the plan projects at that intake — the table shows
whether your goal reaches the target weight in time, and if not, what faster
pace would. No calorie goal? It suggests an intake for each horizon. It's a
planning tool, not a promise — bodies adapt.

## Settings

Under **Settings** you can update sex, birth year, height, and current
weight. BMI is shown with WHO category bands — treat it as one rough signal
among many (it can't tell muscle from fat).

## Install it as a phone app (PWA)

The app installs to your home screen like a native app — full screen, its own
icon, and it keeps working (showing your last data) when the Wi-Fi is down.

**Android (Chrome):** open your page → menu (⋮) → **Add to Home screen**.

**iPhone (Safari):** open your page → **Share** → **Add to Home Screen**.

Dark mode follows your phone's system setting automatically.

---

# Part 2 — Technical guide (for the admin)

## Requirements

- Python 3.11+ on the server machine.
- (Optional but recommended) a local LLM server for AI food entry and label
  photos — see *Switching LLM providers* below. Everything except AI entry
  and label scanning works without one.

## Run it

```bash
./run.sh
```

That's it. `run.sh` creates a virtualenv on first run, installs dependencies,
and starts the server on `0.0.0.0:8000` (reachable from any device on your
Wi-Fi at `http://YOUR_SERVER_IP:8000`). Override the port with
`PORT=9000 ./run.sh`.

## Configuration

Edit `config.yaml`. For machine-specific changes, copy it to
`config.local.yaml` — that file wins and is git-ignored, so updates won't
clobber it.

```yaml
server:
  host: 0.0.0.0        # 0.0.0.0 = reachable from your LAN; use 127.0.0.1 to lock it down
  port: 8000

llm:
  base_url: http://127.0.0.1:8080/v1   # any OpenAI-compatible server
  model: Qwen4-35B-A3B
  api_key: ""          # not needed for Basalt/Ollama/LM Studio
  vision: true         # required for nutrition-label photos

food_data:
  usda_dir: data/usda          # downloaded USDA zips live here
  open_food_facts: true        # live barcode lookup fallback

database:
  path: data/app.db            # single SQLite file — this is what you back up

profiles:                        # first-run seeds only — see below
  - slug: dad                  # slug = the URL part: /p/dad
    name: Dad
  - slug: mom
    name: Mom
  - slug: kid
    name: Kid
```

**Managing profiles:** these entries are only inserted when the database is
empty (first run). After that, profiles are managed in the app itself:

- **Add** — on the "Who's logging?" screen (`/`), tap **Add a profile**.
- **Rename** — Settings → Profile name. Only the display name changes;
  the bookmarked link `/p/<slug>` stays the same.
- **Delete** — Settings → Delete this profile (with a confirm step). This
  permanently removes that person's logs, goals, and history. The last
  remaining profile can't be deleted.

Profiles deleted in the app stay deleted across restarts — they are not
re-seeded from `config.yaml`.

## Switching LLM providers

Any OpenAI-compatible server works — change two lines in `config.yaml`:

| Provider | `base_url` | notes |
|----------|-----------|-------|
| Basalt (default) | `http://127.0.0.1:8080/v1` | local, no key |
| Ollama | `http://localhost:11434/v1` | e.g. `ollama pull qwen2.5`; set `model` to the tag you pulled |
| LM Studio | `http://localhost:1234/v1` | start the local server in LM Studio first |

For **label-photo scanning** the model must support vision (image input).
If you switch to a text-only model, set `vision: false` — AI food entry still
works, photo scanning won't.

Restart the app after changing config.

## Food data

Food search draws on three sources, all local:

1. **USDA FoodData Central** (Foundation, SR Legacy, survey foods) — imported
   into the database by:

   ```bash
   .venv/bin/python scripts/import_usda.py
   ```

   No API key needed; zips (~hundreds of MB) are cached in `data/usda/`.
   Re-run occasionally to refresh. Branded foods are filtered to US products
   (GTIN prefixes 0/3) at import time.

2. **Open Food Facts** — live barcode fallback for non-US products
   (toggle with `food_data.open_food_facts`).

3. **Your custom foods** — created from the dashboard's inline "New food"
   form, nutrition-label photos, or barcode scans of non-US products.

The import is safe to re-run; it upserts and doesn't touch your logs.

## Backups & restore

**Back up** (safe to run while the app is up — uses SQLite's backup API):

```bash
.venv/bin/python scripts/backup.py            # -> backups/donsfitnesspal-<timestamp>.tar.gz
.venv/bin/python scripts/backup.py --keep 5   # also prune to the 5 newest backups
```

Each archive contains a consistent database snapshot, your config files, a
human-readable `custom_foods.json`, and a `manifest.json` with row counts.
The archive includes the USDA reference tables, so a restore is fully
self-contained.

**Restore** (stop the app first — the script refuses to run while it's
listening):

```bash
.venv/bin/python scripts/restore.py backups/donsfitnesspal-<timestamp>.tar.gz
```

The script keeps a safety copy of the current database
(`data/app.db.pre-restore-<timestamp>`) before replacing it, and imports any
custom foods that aren't already present. Add `--yes` to skip the final
prompt. Then start the app again with `./run.sh`.

Suggestion: put a weekly cron job around `backup.py --keep 8` and copy the
`backups/` folder off-machine (or let it live in a synced folder).

## Remote access with Tailscale

The server binds `0.0.0.0` for LAN use. To reach it from anywhere **without
opening ports on your router**, put the server and your phones on the same
Tailscale network (tailnet). This is how this house is set up:

### 1. Account

Sign up for free at [tailscale.com](https://tailscale.com) — easiest with a
Google account. One account covers the whole family.

### 2. Server (Fedora)

```bash
sudo dnf install tailscale          # from the Fedora repo
sudo systemctl enable --now tailscaled
sudo tailscale up                   # prints a login URL — open it, sign in
                                    # with the same Google account
```

Find the server's tailnet address with `tailscale ip -4` (ours is
`100.117.172.18`, machine name `victus`). **This IP never changes** — not
across reboots, Wi-Fi changes, or moving the laptop — so it's safe to
bookmark.

### 3. Phones (iPhone)

1. Install **Tailscale** from the App Store and sign in with the same
   Google account. That's all — devices on the tailnet see each other
   automatically (no admin-console approval needed with default settings).
2. In **Safari**, open `http://100.117.172.18:8000`.
3. Add it like an app: **Share → Add to Home Screen**.

### What works over plain HTTP (and what doesn't)

- **Everything** — logging, dashboard, recipes, goals, weight, profile
  management — works fine over `http://` on the tailnet.
- **Label photos** work too: that button opens the phone's native camera
  app, which doesn't need HTTPS.
- **The live barcode scanner** needs a secure context (HTTPS or localhost).
  It also isn't supported by iOS Safari regardless — the app notices and
  tells you to type the number instead, which works everywhere.
- If you ever want the live scanner / HTTPS, run `tailscale serve --bg 8000`
  on the server and open `https://victus.<tailnet>.ts.net` instead —
  Tailscale provides the certificate automatically and it survives reboots.

### Gotchas

- **Chrome on iPhone can't resolve the name `victus`.** Chrome uses its own
  encrypted DNS that doesn't know Tailscale's names. Use the IP address, or
  turn off Chrome's *Settings → Privacy and Security → Use Secure DNS*.
  Safari has no such problem.
- **Adding a family member's phone:** install Tailscale, sign in with the
  same account, and bookmark their `/p/<slug>` URL on the tailnet address.
  No port forwarding, no exposure to the public internet.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| Phone can't reach the server | On the same Wi-Fi? Try `http://SERVER_IP:8000` from the phone's browser. Check the server machine's firewall allows port 8000. |
| Can't reach the app away from home | Is Tailscale on in the app on both devices? Use the tailnet address `http://100.117.172.18:8000` (not the LAN IP). In Chrome, the name `victus` won't resolve — use the IP (see Remote access gotchas). |
| AI entry says the LLM is unreachable | Is the LLM server running? Does `llm.base_url` match it? Test: `curl http://127.0.0.1:8080/v1/models`. |
| Label photo scan fails | The model must support vision (`llm.vision: true`). Try a sharper, closer photo with the whole label in frame. |
| Barcode not found | Some products aren't in USDA/Open Food Facts yet — use the label-photo option or quick-log instead. |
| Port already in use | `PORT=8081 ./run.sh`, or change `server.port` in config. |
| App looks broken offline | That's expected for the first load without network; once loaded, the offline shell serves your last data. Reconnect to sync. |
| Restore refuses to run | The app (or a test server) is still running — stop it, then re-run restore. |
| Database seems corrupt | Stop the app, restore the newest backup, or the `app.db.pre-restore-*` safety copy. |

## Data & privacy summary

- Everything lives in one SQLite file (`data/app.db`) on your machine.
- The only outbound calls are: USDA downloads (when you run the import),
  Open Food Facts barcode lookups (if enabled), and your local LLM server.
- No analytics, no telemetry, no accounts.