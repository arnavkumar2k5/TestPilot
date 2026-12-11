"""Safe, idempotent importer for legacy JSON exploration and test-plan files.

Never deletes or mutates source JSON files, and never imports malformed,
incomplete, or orphan records.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import ExplorationRecord, TestPlanRecord
from app.db.repository import PersistenceError, PersistenceRepository
from app.db.session import get_engine_and_sessionmaker, reset_db_engines
from app.services.exploration_store import (
    ExplorationStoreError,
    StoredExplorationRecord,
    validate_completed_exploration,
    validate_exploration_id,
)
from app.services.test_plan_store import StoredTestPlanRecord

logger = logging.getLogger(__name__)


@dataclass
class LegacyImportReport:
    """Summary of a legacy JSON-to-PostgreSQL import pass."""

    dry_run: bool = False
    explorations_scanned: int = 0
    explorations_imported: int = 0
    explorations_skipped_existing: int = 0
    explorations_skipped_malformed: int = 0
    test_plans_scanned: int = 0
    test_plans_imported: int = 0
    test_plans_skipped_existing: int = 0
    test_plans_skipped_malformed: int = 0
    skipped_files: list[str] = field(default_factory=list)


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def import_legacy_json_records(
    session: Session,
    *,
    exploration_dir: Path,
    test_plan_dir: Path,
    dry_run: bool = False,
) -> LegacyImportReport:
    """Validate and safely import legacy JSON exploration and test plan files into PostgreSQL."""
    report = LegacyImportReport(dry_run=dry_run)
    repo = PersistenceRepository(session)

    known_exploration_ids: set[str] = set(
        session.scalars(sa.select(ExplorationRecord.exploration_id)).all()
    )

    if exploration_dir.is_dir():
        for file_path in sorted(exploration_dir.glob("*.json")):
            report.explorations_scanned += 1
            try:
                raw_text = file_path.read_text(encoding="utf-8")
                stored = StoredExplorationRecord.model_validate_json(raw_text)
                exp_id = validate_exploration_id(stored.exploration_id)
                validate_completed_exploration(stored.exploration)
            except (OSError, ValidationError, ExplorationStoreError, ValueError) as exc:
                report.explorations_skipped_malformed += 1
                report.skipped_files.append(f"exploration:{file_path.name}:malformed ({type(exc).__name__})")
                logger.warning("Skipping malformed/incomplete legacy exploration %s: %s", file_path.name, exc)
                continue

            if exp_id in known_exploration_ids:
                report.explorations_skipped_existing += 1
                continue

            if not dry_run:
                repo.save_exploration(
                    stored.exploration,
                    scope=stored.scope,
                    created_at=_parse_iso_datetime(stored.saved_at),
                    updated_at=_parse_iso_datetime(stored.saved_at),
                    commit=False,
                )
            known_exploration_ids.add(exp_id)
            report.explorations_imported += 1

    if test_plan_dir.is_dir():
        for file_path in sorted(test_plan_dir.glob("*.json")):
            report.test_plans_scanned += 1
            try:
                raw_text = file_path.read_text(encoding="utf-8")
                stored_plan = StoredTestPlanRecord.model_validate_json(raw_text)
                exp_id = validate_exploration_id(stored_plan.exploration_id)
            except (OSError, ValidationError, ExplorationStoreError, ValueError) as exc:
                report.test_plans_skipped_malformed += 1
                report.skipped_files.append(f"test_plan:{file_path.name}:malformed ({type(exc).__name__})")
                logger.warning("Skipping malformed legacy test plan %s: %s", file_path.name, exc)
                continue

            if exp_id not in known_exploration_ids:
                report.test_plans_skipped_malformed += 1
                report.skipped_files.append(f"test_plan:{file_path.name}:missing_exploration ({exp_id})")
                logger.warning(
                    "Skipping orphaned legacy test plan %s: parent exploration '%s' is not available.",
                    file_path.name,
                    exp_id,
                )
                continue

            existing_plan = session.scalar(
                sa.select(TestPlanRecord.id).where(TestPlanRecord.exploration_id == exp_id)
            )
            if existing_plan is not None:
                report.test_plans_skipped_existing += 1
                continue

            if not dry_run:
                try:
                    repo.save_test_plan(
                        stored_plan.test_plan,
                        exploration_id=exp_id,
                        created_at=_parse_iso_datetime(stored_plan.saved_at),
                        updated_at=_parse_iso_datetime(stored_plan.updated_at),
                        commit=False,
                    )
                except PersistenceError as exc:
                    report.test_plans_skipped_malformed += 1
                    report.skipped_files.append(f"test_plan:{file_path.name}:{exc}")
                    continue

            report.test_plans_imported += 1

    if dry_run:
        session.rollback()
    else:
        session.commit()

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import legacy JSON explorations and test plans into PostgreSQL.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate files and report planned counts without committing database changes.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    settings = get_settings()
    if not settings.database_url:
        logger.error("DATABASE_URL is not configured in environment or backend/.env.")
        return 1

    _, session_factory = get_engine_and_sessionmaker(settings.database_url, echo=settings.database_echo)
    try:
        with session_factory() as session:
            report = import_legacy_json_records(
                session,
                exploration_dir=settings.exploration_store_dir,
                test_plan_dir=settings.test_plan_store_dir,
                dry_run=args.dry_run,
            )
    finally:
        reset_db_engines()

    print(
        f"Legacy import {'(dry-run) ' if report.dry_run else ''}complete: "
        f"explorations scanned={report.explorations_scanned} imported={report.explorations_imported} "
        f"existing={report.explorations_skipped_existing} skipped_invalid={report.explorations_skipped_malformed}; "
        f"test_plans scanned={report.test_plans_scanned} imported={report.test_plans_imported} "
        f"existing={report.test_plans_skipped_existing} skipped_invalid={report.test_plans_skipped_malformed}"
    )
    if report.skipped_files:
        print("Skipped files:")
        for item in report.skipped_files:
            print(f"  - {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
