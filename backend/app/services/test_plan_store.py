"""Simple atomic local JSON-file persistence for generated TestPlan records."""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError

from app.schemas.test import TestExecutionResult, TestPlan
from app.services.exploration_store import validate_exploration_id

logger = logging.getLogger(__name__)


class TestPlanStoreError(RuntimeError):
    """Base error for persisted test plan operations."""

    def __init__(self, message: str, *, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


class TestPlanNotFoundError(TestPlanStoreError):
    """Raised when no persisted test plan exists for the requested exploration ID."""

    def __init__(self, exploration_id: str) -> None:
        super().__init__(
            f"No saved test plan found for exploration '{exploration_id}'. Generate a test plan first.",
            status_code=404,
        )


class MalformedTestPlanError(TestPlanStoreError):
    """Raised when a saved test plan JSON file is malformed or unreadable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=422)


class StoredTestPlanRecord(BaseModel):
    """Persisted wrapper storing a generated TestPlan alongside save/update timestamps."""

    exploration_id: str = Field(..., min_length=8, max_length=64)
    saved_at: str = Field(..., description="UTC ISO-8601 timestamp when initially saved.")
    updated_at: str = Field(..., description="UTC ISO-8601 timestamp when last updated.")
    test_plan: TestPlan


class TestPlanStore:
    """Atomic local JSON-file store for exploration-backed TestPlan records."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)

    def _path_for_id(self, exploration_id: str) -> Path:
        validated_id = validate_exploration_id(exploration_id)
        candidate = (self.base_dir / f"{validated_id}.json").resolve()
        root = self.base_dir.resolve()
        if root not in candidate.parents:
            raise TestPlanStoreError(
                f"Invalid exploration_id path: '{exploration_id}'.",
                status_code=422,
            )
        return candidate

    def _write_record_atomically(self, record: StoredTestPlanRecord) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        target_path = self._path_for_id(record.exploration_id)
        serialized = record.model_dump_json(indent=2)

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.base_dir),
            prefix=f".{record.exploration_id}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_name, target_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def save(
        self,
        test_plan: TestPlan,
        *,
        exploration_id: str | None = None,
    ) -> StoredTestPlanRecord:
        """Persist a validated exploration-backed TestPlan atomically by exploration_id."""
        raw_id = exploration_id or test_plan.exploration_id or ""
        validated_id = validate_exploration_id(raw_id)
        if test_plan.exploration_id != validated_id:
            test_plan = test_plan.model_copy(update={"exploration_id": validated_id})

        now_iso = datetime.now(timezone.utc).isoformat()
        existing_saved_at = now_iso
        existing_path = self._path_for_id(validated_id)
        if existing_path.is_file():
            try:
                existing = StoredTestPlanRecord.model_validate_json(
                    existing_path.read_text(encoding="utf-8")
                )
                existing_saved_at = existing.saved_at
            except (OSError, ValidationError, ValueError):
                pass

        record = StoredTestPlanRecord(
            exploration_id=validated_id,
            saved_at=existing_saved_at,
            updated_at=now_iso,
            test_plan=test_plan,
        )
        self._write_record_atomically(record)

        hostname = (urlsplit(test_plan.url).hostname or "").lower()
        logger.info(
            "TestPlan persisted: exploration_id=%s hostname=%s test_cases=%d",
            validated_id,
            hostname,
            len(test_plan.test_cases),
        )
        return record

    def get(self, exploration_id: str) -> StoredTestPlanRecord:
        """Load and validate a previously persisted TestPlan record."""
        target_path = self._path_for_id(exploration_id)
        if not target_path.is_file():
            raise TestPlanNotFoundError(exploration_id.strip())

        try:
            raw_json = target_path.read_text(encoding="utf-8")
            return StoredTestPlanRecord.model_validate_json(raw_json)
        except (OSError, ValidationError, ValueError) as exc:
            raise MalformedTestPlanError(
                f"Saved test plan for exploration '{exploration_id}' is malformed or unreadable."
            ) from exc

    def update_verification_statuses(
        self,
        exploration_id: str,
        results: list[TestExecutionResult],
    ) -> StoredTestPlanRecord:
        """Update test case verification_status values after actual execution finishes."""
        record = self.get(exploration_id)
        status_by_id = {
            res.test_id: res.verification_status
            for res in results
            if res.completed and res.status in {"passed", "failed"}
        }
        if not status_by_id:
            return record

        updated_cases = [
            tc.model_copy(update={"verification_status": status_by_id[tc.test_id]})
            if tc.test_id in status_by_id
            else tc
            for tc in record.test_plan.test_cases
        ]
        updated_plan = record.test_plan.model_copy(update={"test_cases": updated_cases})
        updated_record = record.model_copy(
            update={
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "test_plan": updated_plan,
            }
        )
        self._write_record_atomically(updated_record)
        logger.info(
            "Updated test verification statuses: exploration_id=%s updated=%s",
            record.exploration_id,
            status_by_id,
        )
        return updated_record
