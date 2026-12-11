"""Simple local JSON-file persistence for completed TinyFish website explorations."""

from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from app.schemas.exploration import WebsiteExploration

logger = logging.getLogger(__name__)

_EXPLORATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")


class ExplorationStoreError(RuntimeError):
    """Base error for exploration persistence operations."""

    def __init__(self, message: str, *, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


class InvalidExplorationIdError(ExplorationStoreError):
    """Raised when an exploration ID fails format validation."""

    def __init__(self, exploration_id: str) -> None:
        super().__init__(
            f"Invalid exploration_id format: '{exploration_id}'.",
            status_code=422,
        )


class ExplorationNotFoundError(ExplorationStoreError):
    """Raised when no saved exploration exists for the requested ID."""

    def __init__(self, exploration_id: str) -> None:
        super().__init__(
            f"Exploration '{exploration_id}' was not found.",
            status_code=404,
        )


class IncompleteExplorationError(ExplorationStoreError):
    """Raised when a saved exploration is incomplete, failed, or unverified."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=422)


class StoredExplorationRecord(BaseModel):
    """Persisted wrapper storing a validated exploration alongside its scope and metadata."""

    exploration_id: str = Field(..., min_length=8, max_length=64)
    scope: str = Field(..., min_length=2, max_length=500)
    saved_at: str = Field(..., description="UTC ISO-8601 timestamp when saved.")
    exploration: WebsiteExploration


def validate_exploration_id(exploration_id: str) -> str:
    """Validate exploration_id format to prevent path traversal and invalid lookups."""
    cleaned = exploration_id.strip()
    if not _EXPLORATION_ID_RE.match(cleaned):
        raise InvalidExplorationIdError(exploration_id)
    return cleaned


def validate_completed_exploration(exploration: WebsiteExploration) -> None:
    """Verify an exploration represents usable, inspected data before saving or generating tests."""
    if not exploration.inspection_performed:
        raise IncompleteExplorationError(
            "Exploration has not been inspected (inspection_performed=false) and cannot be used for test generation."
        )
    if exploration.status == "failed":
        raise IncompleteExplorationError(
            "Exploration ended with status 'failed' and cannot be used for test generation."
        )
    if not exploration.has_usable_data() or not exploration.pages:
        raise IncompleteExplorationError(
            "Exploration is incomplete (no inspected pages or usable site data found)."
        )


class ExplorationStore:
    """Atomic local JSON-file store for completed TinyFish explorations."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)

    def _path_for_id(self, exploration_id: str) -> Path:
        validated_id = validate_exploration_id(exploration_id)
        candidate = (self.base_dir / f"{validated_id}.json").resolve()
        root = self.base_dir.resolve()
        if root not in candidate.parents:
            raise InvalidExplorationIdError(exploration_id)
        return candidate

    def save(
        self,
        exploration: WebsiteExploration,
        *,
        scope: str,
    ) -> StoredExplorationRecord:
        """Validate and atomically persist a completed exploration before Gemini generation."""
        validate_completed_exploration(exploration)
        cleaned_scope = " ".join(scope.split())
        if len(cleaned_scope) < 2:
            raise ValueError("Scope must be at least 2 non-whitespace characters.")

        if exploration.exploration_id:
            exploration_id = validate_exploration_id(exploration.exploration_id)
        else:
            exploration_id = f"exp_{uuid4().hex[:16]}"
            exploration.exploration_id = exploration_id

        record = StoredExplorationRecord(
            exploration_id=exploration_id,
            scope=cleaned_scope,
            saved_at=datetime.now(timezone.utc).isoformat(),
            exploration=exploration,
        )

        self.base_dir.mkdir(parents=True, exist_ok=True)
        target_path = self._path_for_id(exploration_id)
        serialized = record.model_dump_json(indent=2)

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.base_dir),
            prefix=f".{exploration_id}.",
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

        hostname = (urlsplit(exploration.url).hostname or "").lower()
        logger.info(
            "Exploration persisted: exploration_id=%s hostname=%s status=%s pages=%d",
            exploration_id,
            hostname,
            exploration.status,
            len(exploration.pages),
        )
        return record

    def get(self, exploration_id: str) -> StoredExplorationRecord:
        """Load and validate a previously persisted exploration record."""
        target_path = self._path_for_id(exploration_id)
        if not target_path.is_file():
            raise ExplorationNotFoundError(exploration_id.strip())

        try:
            raw_json = target_path.read_text(encoding="utf-8")
            record = StoredExplorationRecord.model_validate_json(raw_json)
        except (OSError, ValidationError, ValueError) as exc:
            raise IncompleteExplorationError(
                f"Saved exploration '{exploration_id}' is malformed or unreadable."
            ) from exc

        validate_completed_exploration(record.exploration)
        return record
