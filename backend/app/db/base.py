"""SQLAlchemy 2.0 declarative base, portable PostgreSQL JSONB type, and timestamp helpers."""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


# Use native PostgreSQL JSONB in production while supporting SQLite JSON in isolated unit tests.
JSONBType = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


class Base(DeclarativeBase):
    """Base declarative class for all TestPilot AI SQLAlchemy 2.0 models."""


class TimestampMixin:
    """Shared created_at and updated_at UTC timestamp columns."""

    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )
