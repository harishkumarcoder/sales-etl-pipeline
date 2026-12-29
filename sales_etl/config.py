"""Runtime settings, read from environment variables (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def _path(name: str, default: str) -> Path:
    p = Path(os.getenv(name, default))
    return p if p.is_absolute() else PROJECT_ROOT / p


class ConfigError(RuntimeError):
    """A required setting is missing."""


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set: copy .env.example to .env and fill it in")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_base_url: str
    api_key: str | None
    api_timeout: float
    incoming_dir: Path
    archive_dir: Path
    quarantine_dir: Path
    customers_file: Path
    max_reject_ratio: float
    freshness_max_age_days: int
    schedule_cron: str
    schedule_timezone: str
    base_currency: str = "USD"


def get_settings() -> Settings:
    """Build settings at call time, so tests and deployments can override env vars."""
    return Settings(
        database_url=_required("DATABASE_URL"),  # never defaulted: it carries credentials
        api_base_url=os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/"),
        api_key=os.getenv("API_KEY") or None,
        api_timeout=float(os.getenv("API_TIMEOUT_SECONDS", "10")),
        incoming_dir=_path("INCOMING_DIR", "data/incoming"),
        archive_dir=_path("ARCHIVE_DIR", "data/archive"),
        quarantine_dir=_path("QUARANTINE_DIR", "data/quarantine"),
        customers_file=_path("CUSTOMERS_FILE", "data/reference/customers.csv"),
        max_reject_ratio=float(os.getenv("MAX_REJECT_RATIO", "0.10")),
        freshness_max_age_days=int(os.getenv("FRESHNESS_MAX_AGE_DAYS", "3")),
        schedule_cron=os.getenv("SCHEDULE_CRON", "0 2 * * *"),
        schedule_timezone=os.getenv("SCHEDULE_TIMEZONE", "UTC"),
    )
