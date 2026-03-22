"""Pydantic settings models for SmartBudget."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings


class WatchSettings(BaseSettings):
    incoming_dir: str = "data/receipts/incoming"
    archive_dir: str = "data/receipts/archive"
    failed_dir: str = "data/receipts/failed"
    debounce_seconds: float = 2.0


class DatabaseSettings(BaseSettings):
    path: str = "data/db/smartbudget.db"


class BudgetSettings(BaseSettings):
    monthly_nok: float = 8000.0
    weekly_nok: float = 2000.0
    alert_thresholds: list[float] = [0.50, 0.80, 1.00]


class SmartBudgetSettings(BaseSettings):
    """Root settings, populated from .env and settings.yaml."""
    model_config = {"env_prefix": "SMARTBUDGET_"}

    watch: WatchSettings = WatchSettings()
    database: DatabaseSettings = DatabaseSettings()
    budget: BudgetSettings = BudgetSettings()
    categories_file: str = "config/categories.json"
    project_root: str = ""

    def resolve_path(self, relative: str) -> Path:
        """Resolve a path relative to the project root."""
        root = Path(self.project_root) if self.project_root else Path.cwd()
        return root / relative

    @property
    def db_path(self) -> Path:
        return self.resolve_path(self.database.path)

    @property
    def incoming_path(self) -> Path:
        return self.resolve_path(self.watch.incoming_dir)

    @property
    def archive_path(self) -> Path:
        return self.resolve_path(self.watch.archive_dir)

    @property
    def failed_path(self) -> Path:
        return self.resolve_path(self.watch.failed_dir)

    @property
    def categories_path(self) -> Path:
        return self.resolve_path(self.categories_file)
