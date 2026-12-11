"""SQLAlchemy 2.0 engine/session factory and FastAPI dependencies."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from threading import Lock
from urllib.parse import urlsplit

import sqlalchemy as sa
from fastapi import Depends, HTTPException, status
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_ENGINE_LOCK = Lock()
_ENGINES: dict[tuple[str, bool], tuple[Engine, sessionmaker[Session]]] = {}


class DatabaseNotConfiguredError(RuntimeError):
    """Raised when PostgreSQL persistence is required but DATABASE_URL is unset."""


def normalize_sqlalchemy_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to use psycopg v3 while leaving SQLite test URLs intact."""
    cleaned = raw_url.strip()
    lowered = cleaned.lower()
    if lowered.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if lowered.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def redacted_database_label(raw_url: str) -> str:
    """Return scheme/host/db without exposing credentials for safe logging."""
    try:
        parsed = urlsplit(raw_url)
        host = parsed.hostname or "local"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port}{parsed.path}"
    except ValueError:
        return "configured-database"


def _attach_sqlite_foreign_keys_pragma(engine: Engine) -> None:
    @sa.event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_engine_and_sessionmaker(
    database_url: str,
    *,
    echo: bool = False,
) -> tuple[Engine, sessionmaker[Session]]:
    """Return a cached SQLAlchemy 2.0 Engine and sessionmaker for the given URL."""
    normalized = normalize_sqlalchemy_url(database_url)
    if not normalized:
        raise DatabaseNotConfiguredError(
            "DATABASE_URL is not configured. Set DATABASE_URL in backend/.env before using database endpoints."
        )

    cache_key = (normalized, bool(echo))
    with _ENGINE_LOCK:
        existing = _ENGINES.get(cache_key)
        if existing is not None:
            return existing

        engine_kwargs: dict[str, object] = {
            "echo": bool(echo),
            "future": True,
            "pool_pre_ping": True,
        }
        is_sqlite = normalized.lower().startswith("sqlite")
        if is_sqlite:
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in normalized or normalized.lower().endswith("sqlite://"):
                engine_kwargs["poolclass"] = StaticPool

        engine = sa.create_engine(normalized, **engine_kwargs)
        if is_sqlite:
            _attach_sqlite_foreign_keys_pragma(engine)

        factory = sessionmaker(
            bind=engine,
            class_=Session,
            autoflush=False,
            expire_on_commit=False,
        )
        _ENGINES[cache_key] = (engine, factory)
        logger.info("Initialized SQLAlchemy engine for %s", redacted_database_label(normalized))
        return engine, factory


def reset_db_engines() -> None:
    """Dispose all cached SQLAlchemy engines (used in shutdown and isolated tests)."""
    with _ENGINE_LOCK:
        for engine, _ in _ENGINES.values():
            try:
                engine.dispose()
            except Exception:
                pass
        _ENGINES.clear()


def get_db_optional(
    app_settings: Settings = Depends(get_settings),
) -> Iterator[Session | None]:
    """Yield an active SQLAlchemy Session when DATABASE_URL is configured, else None."""
    if not app_settings.database_url:
        yield None
        return

    _, session_factory = get_engine_and_sessionmaker(
        app_settings.database_url,
        echo=app_settings.database_echo,
    )
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def get_db(
    app_settings: Settings = Depends(get_settings),
) -> Iterator[Session]:
    """FastAPI dependency requiring an active configured SQLAlchemy database session."""
    if not app_settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "PostgreSQL database is not configured. Set DATABASE_URL in backend/.env "
                "and run 'alembic upgrade head'."
            ),
        )

    _, session_factory = get_engine_and_sessionmaker(
        app_settings.database_url,
        echo=app_settings.database_echo,
    )
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
