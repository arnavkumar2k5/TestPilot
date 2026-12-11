"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

BACKEND_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BACKEND_DIR / ".env"

# Load backend/.env without overriding variables already set in the process environment.
load_dotenv(dotenv_path=ENV_FILE, override=False)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_TIMEOUT_SECONDS = 60
DEFAULT_TINYFISH_BASE_URL = "https://agent.tinyfish.ai"
DEFAULT_TINYFISH_TIMEOUT_SECONDS = 180
DEFAULT_MAX_EXPLORED_PAGES = 3
DEFAULT_EXPLORATION_STORE_DIR = BACKEND_DIR / "data" / "explorations"
DEFAULT_TEST_PLAN_STORE_DIR = BACKEND_DIR / "data" / "test_plans"
DEFAULT_EXECUTION_ARTIFACTS_DIR = BACKEND_DIR / "data" / "executions"
DEFAULT_PLAYWRIGHT_HEADLESS = True
DEFAULT_PLAYWRIGHT_TIMEOUT_MS = 10000
DEFAULT_PLAYWRIGHT_DOM_INSPECTION_ENABLED = True
DEFAULT_DOM_INSPECTION_PAGE_TIMEOUT_MS = 8000
DEFAULT_DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS = 30.0
DEFAULT_FRONTEND_URL = "http://localhost:3000"


class Settings(BaseModel):
    """Runtime configuration for the TestPilot AI backend."""

    app_name: str = Field(default="TestPilot AI API")
    app_version: str = Field(default="0.2.0")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default=DEFAULT_GEMINI_MODEL)
    gemini_timeout_seconds: int = Field(
        default=DEFAULT_GEMINI_TIMEOUT_SECONDS,
        ge=1,
        le=300,
    )
    tinyfish_api_key: str = Field(default="")
    tinyfish_base_url: str = Field(default=DEFAULT_TINYFISH_BASE_URL)
    tinyfish_timeout_seconds: int = Field(
        default=DEFAULT_TINYFISH_TIMEOUT_SECONDS,
        ge=5,
        le=600,
    )
    max_explored_pages: int = Field(
        default=DEFAULT_MAX_EXPLORED_PAGES,
        ge=1,
        le=20,
    )
    exploration_store_dir: Path = Field(default=DEFAULT_EXPLORATION_STORE_DIR)
    test_plan_store_dir: Path = Field(default=DEFAULT_TEST_PLAN_STORE_DIR)
    execution_artifacts_dir: Path = Field(default=DEFAULT_EXECUTION_ARTIFACTS_DIR)
    playwright_headless: bool = Field(default=DEFAULT_PLAYWRIGHT_HEADLESS)
    playwright_timeout_ms: int = Field(
        default=DEFAULT_PLAYWRIGHT_TIMEOUT_MS,
        ge=1000,
        le=60000,
    )
    playwright_dom_inspection_enabled: bool = Field(
        default=DEFAULT_PLAYWRIGHT_DOM_INSPECTION_ENABLED
    )
    dom_inspection_page_timeout_ms: int = Field(
        default=DEFAULT_DOM_INSPECTION_PAGE_TIMEOUT_MS,
        ge=1000,
        le=30000,
    )
    dom_inspection_total_timeout_seconds: float = Field(
        default=DEFAULT_DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS,
        ge=2.0,
        le=120.0,
    )
    database_url: str = Field(default="")
    database_echo: bool = Field(default=False)
    frontend_url: str = Field(default=DEFAULT_FRONTEND_URL)

    @field_validator("gemini_api_key", "tinyfish_api_key", mode="before")
    @classmethod
    def _clean_secret(cls, value: object) -> str:
        return str(value or "").strip()

    @field_validator("database_url", mode="before")
    @classmethod
    def _clean_database_url(cls, value: object) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            return ""
        lowered = cleaned.lower()
        allowed_prefixes = ("postgresql+psycopg://", "postgresql://", "postgres://", "sqlite://")
        if not lowered.startswith(allowed_prefixes):
            raise ValueError(
                "DATABASE_URL must use postgresql+psycopg://, postgresql://, or sqlite://."
            )
        return cleaned

    @field_validator("database_echo", mode="before")
    @classmethod
    def _clean_database_echo(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        cleaned = str(value or "false").strip().lower()
        return cleaned in {"1", "true", "yes", "on"}

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _clean_model(cls, value: object) -> str:
        cleaned = str(value or "").strip()
        return cleaned or DEFAULT_GEMINI_MODEL

    @field_validator("gemini_timeout_seconds", mode="before")
    @classmethod
    def _clean_gemini_timeout(cls, value: object) -> int:
        if value is None or str(value).strip() == "":
            return DEFAULT_GEMINI_TIMEOUT_SECONDS
        return int(str(value).strip())

    @field_validator("tinyfish_base_url", mode="before")
    @classmethod
    def _clean_tinyfish_base_url(cls, value: object) -> str:
        cleaned = str(value or "").strip().rstrip("/")
        if not cleaned:
            return DEFAULT_TINYFISH_BASE_URL
        parsed = urlsplit(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("TINYFISH_BASE_URL must be a valid http or https URL.")
        return cleaned

    @field_validator("tinyfish_timeout_seconds", mode="before")
    @classmethod
    def _clean_timeout(cls, value: object) -> int:
        if value is None or str(value).strip() == "":
            return DEFAULT_TINYFISH_TIMEOUT_SECONDS
        return int(str(value).strip())

    @field_validator("max_explored_pages", mode="before")
    @classmethod
    def _clean_max_pages(cls, value: object) -> int:
        if value is None or str(value).strip() == "":
            return DEFAULT_MAX_EXPLORED_PAGES
        return int(str(value).strip())

    @field_validator("exploration_store_dir", "test_plan_store_dir", "execution_artifacts_dir", mode="before")
    @classmethod
    def _clean_store_dir(cls, value: object, info: Any) -> Path:
        defaults = {
            "exploration_store_dir": DEFAULT_EXPLORATION_STORE_DIR,
            "test_plan_store_dir": DEFAULT_TEST_PLAN_STORE_DIR,
            "execution_artifacts_dir": DEFAULT_EXECUTION_ARTIFACTS_DIR,
        }
        if value is None or str(value).strip() == "":
            return defaults.get(info.field_name, DEFAULT_EXPLORATION_STORE_DIR)
        return Path(str(value).strip())

    @field_validator("playwright_headless", "playwright_dom_inspection_enabled", mode="before")
    @classmethod
    def _clean_playwright_headless(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        cleaned = str(value or "true").strip().lower()
        return cleaned not in {"0", "false", "no", "off"}

    @field_validator("playwright_timeout_ms", mode="before")
    @classmethod
    def _clean_playwright_timeout_ms(cls, value: object) -> int:
        if value is None or str(value).strip() == "":
            return DEFAULT_PLAYWRIGHT_TIMEOUT_MS
        return int(str(value).strip())

    @field_validator("dom_inspection_page_timeout_ms", mode="before")
    @classmethod
    def _clean_dom_inspection_page_timeout_ms(cls, value: object) -> int:
        if value is None or str(value).strip() == "":
            return DEFAULT_DOM_INSPECTION_PAGE_TIMEOUT_MS
        return int(str(value).strip())

    @field_validator("dom_inspection_total_timeout_seconds", mode="before")
    @classmethod
    def _clean_dom_inspection_total_timeout_seconds(cls, value: object) -> float:
        if value is None or str(value).strip() == "":
            return DEFAULT_DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS
        return float(str(value).strip())

    @field_validator("frontend_url", mode="before")
    @classmethod
    def _clean_frontend_url(cls, value: object) -> str:
        cleaned = str(value or "").strip().rstrip("/")
        return cleaned or DEFAULT_FRONTEND_URL

    @property
    def cors_origins(self) -> list[str]:
        """Return allowed CORS origins, deduplicated while preserving order."""
        candidates = [
            self.frontend_url,
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ]
        origins: list[str] = []
        for origin in candidates:
            normalized = origin.rstrip("/")
            if normalized and normalized not in origins:
                origins.append(normalized)
        return origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from environment variables."""
    load_dotenv(dotenv_path=ENV_FILE, override=False)
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        gemini_timeout_seconds=os.getenv(
            "GEMINI_TIMEOUT_SECONDS", str(DEFAULT_GEMINI_TIMEOUT_SECONDS)
        ),
        tinyfish_api_key=os.getenv("TINYFISH_API_KEY", ""),
        tinyfish_base_url=os.getenv("TINYFISH_BASE_URL", DEFAULT_TINYFISH_BASE_URL),
        tinyfish_timeout_seconds=os.getenv(
            "TINYFISH_TIMEOUT_SECONDS", str(DEFAULT_TINYFISH_TIMEOUT_SECONDS)
        ),
        max_explored_pages=os.getenv(
            "MAX_EXPLORED_PAGES", str(DEFAULT_MAX_EXPLORED_PAGES)
        ),
        exploration_store_dir=os.getenv(
            "EXPLORATION_STORE_DIR", str(DEFAULT_EXPLORATION_STORE_DIR)
        ),
        test_plan_store_dir=os.getenv(
            "TEST_PLAN_STORE_DIR", str(DEFAULT_TEST_PLAN_STORE_DIR)
        ),
        execution_artifacts_dir=os.getenv(
            "EXECUTION_ARTIFACTS_DIR", str(DEFAULT_EXECUTION_ARTIFACTS_DIR)
        ),
        playwright_headless=os.getenv(
            "PLAYWRIGHT_HEADLESS", str(DEFAULT_PLAYWRIGHT_HEADLESS)
        ),
        playwright_timeout_ms=os.getenv(
            "PLAYWRIGHT_TIMEOUT_MS", str(DEFAULT_PLAYWRIGHT_TIMEOUT_MS)
        ),
        playwright_dom_inspection_enabled=os.getenv(
            "PLAYWRIGHT_DOM_INSPECTION_ENABLED",
            str(DEFAULT_PLAYWRIGHT_DOM_INSPECTION_ENABLED),
        ),
        dom_inspection_page_timeout_ms=os.getenv(
            "DOM_INSPECTION_PAGE_TIMEOUT_MS",
            str(DEFAULT_DOM_INSPECTION_PAGE_TIMEOUT_MS),
        ),
        dom_inspection_total_timeout_seconds=os.getenv(
            "DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS",
            str(DEFAULT_DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS),
        ),
        database_url=os.getenv("DATABASE_URL", ""),
        database_echo=os.getenv("DATABASE_ECHO", "false"),
        frontend_url=os.getenv("FRONTEND_URL", DEFAULT_FRONTEND_URL),
    )
