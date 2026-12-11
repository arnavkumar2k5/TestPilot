"""Database layer exports for TestPilot AI."""

from app.db.base import Base, JSONBType, TimestampMixin
from app.db.models import (
    EvidenceRecord,
    ExplorationRecord,
    Project,
    TestExecutionRecord,
    TestPlanRecord,
    TestStepResultRecord,
)
from app.db.session import (
    DatabaseNotConfiguredError,
    get_db,
    get_db_optional,
    get_engine_and_sessionmaker,
    normalize_sqlalchemy_url,
    reset_db_engines,
)

__all__ = [
    "Base",
    "DatabaseNotConfiguredError",
    "EvidenceRecord",
    "ExplorationRecord",
    "JSONBType",
    "Project",
    "TestExecutionRecord",
    "TestPlanRecord",
    "TestStepResultRecord",
    "TimestampMixin",
    "get_db",
    "get_db_optional",
    "get_engine_and_sessionmaker",
    "normalize_sqlalchemy_url",
    "reset_db_engines",
]
