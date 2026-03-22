"""Configuration loader — merges settings.yaml + .env into SmartBudgetSettings."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from smartbudget.config.models import (
    BudgetSettings,
    DatabaseSettings,
    SmartBudgetSettings,
    WatchSettings,
)


def find_project_root() -> Path:
    """Walk up from CWD looking for pyproject.toml to find project root."""
    current = Path.cwd()
    for parent in [current, *current.parents]:
        if (parent / "pyproject.toml").exists() and (parent / "smartbudget").is_dir():
            return parent
    return current


def load_settings(project_root: Path | None = None) -> SmartBudgetSettings:
    """Load settings from settings.yaml and environment variables."""
    if project_root is None:
        project_root = find_project_root()

    settings_path = project_root / "config" / "settings.yaml"
    data = {}
    if settings_path.exists():
        with open(settings_path) as f:
            data = yaml.safe_load(f) or {}

    watch = WatchSettings(**data.get("watch", {}))
    database = DatabaseSettings(**data.get("database", {}))
    budget = BudgetSettings(**data.get("budget", {}))

    return SmartBudgetSettings(
        watch=watch,
        database=database,
        budget=budget,
        categories_file=data.get("categories_file", "config/categories.json"),
        project_root=str(project_root),
    )


def load_categories(settings: SmartBudgetSettings) -> dict[str, str]:
    """Load categories.json into a flat {item_name: category} lookup dict."""
    path = settings.categories_path
    if not path.exists():
        return {}

    with open(path) as f:
        raw = json.load(f)

    lookup: dict[str, str] = {}
    for _group_key, group in raw.items():
        category = group["category"]
        for item in group["items"]:
            lookup[item.lower()] = category
    return lookup
