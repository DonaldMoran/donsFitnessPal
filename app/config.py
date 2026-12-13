"""Configuration loading.

Loads config.yaml, then overlays config.local.yaml if present.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8000


@dataclass
class LLMConfig:
    base_url: str = "http://127.0.0.1:8080/v1"
    model: str = ""
    api_key: str = ""
    vision: bool = True


@dataclass
class FoodDataConfig:
    usda_dir: str = "data/usda"
    open_food_facts: bool = True


@dataclass
class DatabaseConfig:
    path: str = "data/app.db"


@dataclass
class ProfileConfig:
    slug: str
    name: str


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    food_data: FoodDataConfig = field(default_factory=FoodDataConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    profiles: list[ProfileConfig] = field(default_factory=list)

    @property
    def db_path(self) -> Path:
        p = Path(self.database.path)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def usda_dir(self) -> Path:
        p = Path(self.food_data.usda_dir)
        return p if p.is_absolute() else PROJECT_ROOT / p


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config() -> AppConfig:
    raw: dict = {}
    config_file = PROJECT_ROOT / "config.yaml"
    local_file = PROJECT_ROOT / "config.local.yaml"
    if config_file.exists():
        raw.update(yaml.safe_load(config_file.read_text()) or {})
    if local_file.exists():
        raw = _deep_merge(raw, yaml.safe_load(local_file.read_text()) or {})

    server = ServerConfig(**(raw.get("server") or {}))
    llm = LLMConfig(**(raw.get("llm") or {}))
    food_data = FoodDataConfig(**(raw.get("food_data") or {}))
    database = DatabaseConfig(**(raw.get("database") or {}))
    profiles = [ProfileConfig(**p) for p in (raw.get("profiles") or [])]
    return AppConfig(server=server, llm=llm, food_data=food_data,
                     database=database, profiles=profiles)