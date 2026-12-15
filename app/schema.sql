-- donsFitnessPal schema
-- Simple, forward-compatible: additive migrations appended at the bottom.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,          -- url segment: /p/dad
    name TEXT NOT NULL,
    sex TEXT,                            -- 'm' | 'f' | NULL
    birth_year INTEGER,
    height_in REAL,                      -- inches (US units first)
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Daily goals per profile. No caps enforced anywhere in code.
CREATE TABLE IF NOT EXISTS goals (
    profile_id INTEGER PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    calorie_target REAL,
    protein_g REAL,
    carbs_g REAL,
    fat_g REAL,
    water_oz REAL,
    weight_target_lb REAL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Custom foods created by users (incl. label-photo extraction results).
-- Nutrition stored per 100 g; serving rows optional for convenience.
CREATE TABLE IF NOT EXISTS foods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,  -- NULL = global custom food
    name TEXT NOT NULL,
    brand TEXT,
    source TEXT NOT NULL DEFAULT 'custom',   -- 'custom' | 'label_photo' | 'off'
    barcode TEXT,
    kcal_per_100g REAL,
    protein_g_per_100g REAL,
    carbs_g_per_100g REAL,
    fat_g_per_100g REAL,
    fiber_g_per_100g REAL,
    sugar_g_per_100g REAL,
    sodium_mg_per_100g REAL,
    serving_grams REAL,                    -- typical serving size in grams, if known
    serving_label TEXT,                    -- e.g. '1 cup', '1 bar'
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_foods_name ON foods(name);
CREATE INDEX IF NOT EXISTS idx_foods_barcode ON foods(barcode);
-- Quick-add list only ever reads user foods (custom / label_photo / off);
-- this partial index keeps that query off the ~273K imported branded rows.
CREATE INDEX IF NOT EXISTS idx_foods_user ON foods(profile_id, name)
    WHERE source <> 'usda_branded';

-- Logged food entries. grams is the source of truth; display units derived.
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    meal TEXT NOT NULL DEFAULT 'snack',    -- 'breakfast' | 'lunch' | 'dinner' | 'snack'
    food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL,       -- custom food
    usda_fdc_id INTEGER,                   -- FK into usda_foods when from USDA DB
    off_product_id TEXT,                   -- Open Food Facts id when from OFF
    recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,  -- set when this entry logged a saved recipe
    name_snapshot TEXT NOT NULL,           -- food name at log time (survives food deletion)
    grams REAL NOT NULL,
    kcal REAL, protein_g REAL, carbs_g REAL, fat_g REAL,
    logged_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT                        -- soft delete for undo window
);
CREATE INDEX IF NOT EXISTS idx_entries_profile_day ON entries(profile_id, logged_at);
CREATE INDEX IF NOT EXISTS idx_entries_meal ON entries(profile_id, meal);

-- Recipes: a named collection of foods with quantities.
CREATE TABLE IF NOT EXISTS recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    servings REAL NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS recipe_ingredients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL,
    usda_fdc_id INTEGER,
    name_snapshot TEXT NOT NULL,
    grams REAL NOT NULL
);

-- Exercise log.
CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    minutes REAL,
    kcal REAL,
    logged_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_exercises_profile_day ON exercises(profile_id, logged_at);

-- Weight & body measurements.
CREATE TABLE IF NOT EXISTS body_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'weight',   -- 'weight' | 'waist' | ...
    value REAL NOT NULL,                   -- lb for weight, inches for waist
    measured_on TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    note TEXT,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_body_profile_day ON body_metrics(profile_id, measured_on);

-- Water intake.
CREATE TABLE IF NOT EXISTS water_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    ounces REAL NOT NULL,
    logged_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_water_profile_day ON water_logs(profile_id, logged_at);

-- Per-food correction memory: guardrails learn from user corrections.
-- e.g. after user says "that was 1 serving" for beef, we stop questioning it.
CREATE TABLE IF NOT EXISTS food_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    food_key TEXT NOT NULL,                -- normalized food name
    grams REAL,                            -- corrected/confirmed amount
    times_confirmed INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE(profile_id, food_key)
);

-- ============ Migrations (append below, never edit above) ============

-- Phase 2: local USDA FoodData Central database (populated by scripts/import_usda.py).
-- Foundation / SR Legacy / FNDDS rows live here; US branded rows go into `foods`
-- with source='usda_branded' and barcode set.
CREATE TABLE IF NOT EXISTS usda_foods (
    fdc_id INTEGER PRIMARY KEY,
    data_type TEXT NOT NULL,              -- 'Foundation' | 'SR Legacy' | 'FNDDS'
    description TEXT NOT NULL,
    kcal_per_100g REAL,
    protein_g_per_100g REAL,
    carbs_g_per_100g REAL,
    fat_g_per_100g REAL,
    fiber_g_per_100g REAL,
    sugar_g_per_100g REAL,
    sodium_mg_per_100g REAL,
    serving_grams REAL,
    serving_label TEXT
);
CREATE INDEX IF NOT EXISTS idx_usda_desc ON usda_foods(description);

-- Phase 4: coach chat history. Soft delete (deleted_at) so "clear chat"
-- can be undone; history is kept per profile until the user clears it.
CREATE TABLE IF NOT EXISTS coach_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                   -- 'user' | 'assistant'
    content TEXT NOT NULL,
    searched INTEGER NOT NULL DEFAULT 0,  -- 1 when the reply used web search
    logged_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_coach_msgs ON coach_messages(profile_id, deleted_at);