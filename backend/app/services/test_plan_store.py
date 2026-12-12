"""Simple atomic local JSON-file persistence for generated TestPlan records."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - non-Windows POSIX
    msvcrt = None  # type: ignore[assignment]

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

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


class TestPlanConflictError(TestPlanStoreError):
    """Raised when a lock timeout or optimistic concurrency version conflict occurs."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class TestPlanWriteError(TestPlanStoreError):
    """Raised when persisting a test plan JSON file fails due to disk/I/O error."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=500)


class StoredTestPlanRecord(BaseModel):
    """Persisted wrapper storing a generated TestPlan alongside save/update timestamps."""

    exploration_id: str = Field(..., min_length=8, max_length=64)
    saved_at: str = Field(..., description="UTC ISO-8601 timestamp when initially saved.")
    updated_at: str = Field(..., description="UTC ISO-8601 timestamp when last updated.")
    test_plan: TestPlan


def _next_monotonic_iso(previous_iso: str | None) -> str:
    """Return a UTC ISO-8601 timestamp strictly greater than `previous_iso`."""
    now_dt = datetime.now(timezone.utc)
    if previous_iso:
        try:
            prev_dt = datetime.fromisoformat(previous_iso)
            if prev_dt.tzinfo is None:
                prev_dt = prev_dt.replace(tzinfo=timezone.utc)
            if now_dt <= prev_dt:
                now_dt = prev_dt + timedelta(microseconds=1)
        except ValueError:
            pass
    return now_dt.isoformat()


_UNSET: Any = object()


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
        serialized = record.model_dump_json(indent=2)
        tmp_name: str | None = None
        try:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            target_path = self._path_for_id(record.exploration_id)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.base_dir),
                prefix=f".{record.exploration_id}.",
                suffix=".tmp",
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_name, target_path)
        except OSError as exc:
            if tmp_name and os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            raise TestPlanWriteError(
                f"Failed to persist test plan for exploration '{record.exploration_id}' to disk: {type(exc).__name__}."
            ) from exc
        except Exception:
            if tmp_name and os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            raise

    def save(
        self,
        test_plan: TestPlan,
        *,
        exploration_id: str | None = None,
        expected_updated_at: Any = _UNSET,
    ) -> StoredTestPlanRecord:
        """Persist a validated exploration-backed TestPlan atomically under per-plan lock."""
        raw_id = exploration_id or test_plan.exploration_id or ""
        validated_id = validate_exploration_id(raw_id)
        if test_plan.exploration_id != validated_id:
            test_plan = test_plan.model_copy(update={"exploration_id": validated_id})

        with self._advisory_lock(validated_id):
            now_iso = _next_monotonic_iso(None)
            existing_saved_at = now_iso
            existing_updated_at: str | None = None
            existing_path = self._path_for_id(validated_id)
            file_exists = existing_path.is_file()
            if file_exists:
                try:
                    existing = StoredTestPlanRecord.model_validate_json(
                        existing_path.read_text(encoding="utf-8")
                    )
                    existing_saved_at = existing.saved_at
                    existing_updated_at = existing.updated_at
                except (OSError, ValidationError, ValueError):
                    existing = None
            if expected_updated_at is not _UNSET:
                if expected_updated_at is None:
                    if file_exists:
                        raise TestPlanConflictError(
                            f"Test plan '{validated_id}' was created concurrently; reload and retry."
                        )
                elif not file_exists or existing_updated_at != expected_updated_at:
                    raise TestPlanConflictError(
                        f"Test plan '{validated_id}' was modified concurrently; reload and retry."
                    )

            record = StoredTestPlanRecord(
                exploration_id=validated_id,
                saved_at=existing_saved_at,
                updated_at=_next_monotonic_iso(existing_updated_at),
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
        *,
        lock_timeout_seconds: float = 2.0,
    ) -> StoredTestPlanRecord:
        """Update test case verification_status values atomically under per-plan lock with retry."""
        validated_id = validate_exploration_id(exploration_id)
        status_by_id = {
            res.test_id: res.verification_status
            for res in results
            if res.completed and res.status in {"passed", "failed"}
        }
        with self._advisory_lock(validated_id, timeout_seconds=lock_timeout_seconds):
            record = self.get(validated_id)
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
                    "updated_at": _next_monotonic_iso(record.updated_at),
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

    _THREAD_LOCKS_GUARD = threading.Lock()
    _THREAD_LOCKS: dict[Path, threading.Lock] = {}

    def _lock_path_for_id(self, exploration_id: str) -> Path:
        validated_id = validate_exploration_id(exploration_id)
        return self.base_dir / f"{validated_id}.json.lock"

    @contextmanager
    def _advisory_lock(
        self,
        exploration_id: str,
        *,
        timeout_seconds: float = 0.0,
    ) -> Iterator[None]:
        """Acquire in-process + OS file advisory lock with optional bounded retry."""
        lock_path = self._lock_path_for_id(exploration_id)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        resolved = lock_path.resolve()
        with self._THREAD_LOCKS_GUARD:
            thread_lock = self._THREAD_LOCKS.get(resolved)
            if thread_lock is None:
                thread_lock = threading.Lock()
                self._THREAD_LOCKS[resolved] = thread_lock

        deadline = time.monotonic() + max(timeout_seconds, 0.0)
        acquired_handle = None
        while True:
            if not thread_lock.acquire(blocking=False):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TestPlanConflictError(
                        f"Test plan '{exploration_id}' is currently locked by another request."
                    )
                time.sleep(min(0.015, remaining))
                continue

            handle = None
            os_locked = False
            try:
                try:
                    handle = open(resolved, "a+b")
                    fd = handle.fileno()
                    if os.fstat(fd).st_size == 0:
                        handle.write(b"\0")
                        handle.flush()
                    handle.seek(0)
                except OSError as exc:
                    raise TestPlanWriteError(
                        f"Failed to open advisory lock file for exploration '{exploration_id}': {type(exc).__name__}."
                    ) from exc

                if msvcrt is not None:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        os_locked = True
                    except OSError:
                        os_locked = False
                elif fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        os_locked = True
                    except OSError:
                        os_locked = False
                else:
                    os_locked = True
            except Exception:
                if handle is not None:
                    handle.close()
                thread_lock.release()
                raise

            if os_locked:
                acquired_handle = handle
                break

            handle.close()
            thread_lock.release()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TestPlanConflictError(
                    f"Test plan '{exploration_id}' is locked by another process."
                )
            time.sleep(min(0.015, remaining))

        try:
            yield
        finally:
            try:
                acquired_handle.seek(0)
                if msvcrt is not None:
                    msvcrt.locking(acquired_handle.fileno(), msvcrt.LK_UNLCK, 1)
                elif fcntl is not None:
                    fcntl.flock(acquired_handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            acquired_handle.close()
            thread_lock.release()

    def verify_version_unmodified(
        self,
        exploration_id: str,
        *,
        expected_updated_at: str,
    ) -> None:
        """Verify under advisory lock that the saved JSON plan matches `expected_updated_at`."""
        validated_id = validate_exploration_id(exploration_id)
        with self._advisory_lock(validated_id):
            current = self.get(validated_id)
            if current.updated_at != expected_updated_at:
                raise TestPlanConflictError(
                    f"Test plan '{validated_id}' was modified concurrently; reload and retry."
                )

    def update_if_unmodified(
        self,
        exploration_id: str,
        updated_plan: TestPlan,
        *,
        expected_updated_at: str,
    ) -> StoredTestPlanRecord:
        """Atomically update the JSON TestPlan record if `updated_at` matches under advisory lock."""
        validated_id = validate_exploration_id(exploration_id)
        with self._advisory_lock(validated_id):
            current = self.get(validated_id)
            if current.updated_at != expected_updated_at:
                raise TestPlanConflictError(
                    f"Test plan '{validated_id}' was modified concurrently; reload and retry."
                )
            next_iso = _next_monotonic_iso(current.updated_at)

            next_plan = updated_plan
            if next_plan.exploration_id != validated_id:
                next_plan = next_plan.model_copy(update={"exploration_id": validated_id})

            updated_record = current.model_copy(
                update={
                    "updated_at": next_iso,
                    "test_plan": next_plan,
                }
            )
            self._write_record_atomically(updated_record)
            return updated_record
