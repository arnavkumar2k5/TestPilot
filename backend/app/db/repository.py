"""Repository layer for TestPilot AI PostgreSQL persistence using SQLAlchemy 2.0."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.db.base import utc_now
from app.db.models import (
    EvidenceRecord,
    ExplorationRecord,
    Project,
    TestExecutionRecord,
    TestPlanRecord,
    TestStepResultRecord,
)
from app.schemas.exploration import WebsiteExploration
from app.schemas.persistence import (
    DashboardExecutionRunCounts,
    DashboardSummaryResponse,
    DashboardTestCaseOutcomeCounts,
    EvidenceMetadataItem,
    ExecutionDetail,
    ExecutionHistoryItem,
    ExplorationDetail,
    ExplorationSummaryItem,
    ProjectDetail,
    ProjectSummary,
    TestPlanDetail,
    TestPlanSummaryItem,
)
from app.schemas.test import ExecutionSummary, TestExecutionResult, TestPlan, TestStepResult
from app.services.exploration_store import (
    StoredExplorationRecord,
    validate_completed_exploration,
    validate_exploration_id,
)
from app.services.test_plan_store import StoredTestPlanRecord

logger = logging.getLogger(__name__)


_UNSET: Any = object()


def _to_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC, preserving microsecond precision."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _next_monotonic_utc(*existing: datetime | None, candidate: datetime | None = None) -> datetime:
    """Return a UTC-aware datetime strictly greater than all existing timestamps."""
    now_ts = _to_utc(candidate or utc_now())
    floor_ts: datetime | None = None
    for ts in existing:
        if ts is None:
            continue
        ts_utc = _to_utc(ts)
        if floor_ts is None or ts_utc > floor_ts:
            floor_ts = ts_utc
    if floor_ts is not None and now_ts <= floor_ts:
        return floor_ts + timedelta(microseconds=1)
    return now_ts


class PersistenceError(RuntimeError):
    """Base error for PostgreSQL repository operations."""

    def __init__(self, message: str, *, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


class RecordNotFoundError(PersistenceError):
    """Raised when a requested project, exploration, test plan, or execution is missing."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class ConcurrentModificationError(PersistenceError):
    """Raised when an optimistic compare-and-swap update detects a concurrent write."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


def normalize_project_origin(url: str) -> tuple[str, str, str]:
    """Return (normalized_origin, hostname, root_base_url) for a website URL."""
    parsed = urlsplit(url.strip())
    scheme = (parsed.scheme or "https").lower()
    hostname = (parsed.hostname or "").strip().lower()
    netloc = (parsed.netloc or hostname).strip().lower()
    if not hostname or not netloc:
        raise PersistenceError(f"Cannot derive project origin from URL '{url}'.", status_code=422)
    origin = f"{scheme}://{netloc}"
    return origin, hostname, f"{origin}/"


def _parse_optional_uuid(raw_id: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw_id.strip())
    except (ValueError, AttributeError):
        return None


def _derive_execution_status(summary: ExecutionSummary) -> str:
    if summary.automation_error_count > 0 and summary.passed_count == 0 and summary.failed_count == 0:
        return "error"
    if summary.failed_count > 0:
        return "failed"
    if summary.blocked_count > 0 and summary.passed_count == 0 and summary.automation_error_count == 0:
        return "blocked"
    if summary.passed_count > 0 and (summary.blocked_count > 0 or summary.automation_error_count > 0):
        return "partial"
    if summary.passed_count > 0:
        return "passed"
    return "blocked"


def _count_total_links(exploration: WebsiteExploration) -> int:
    seen = {
        ((lnk.text or "").strip().lower(), (lnk.url or "").strip().lower())
        for lnk in [*exploration.navigation, *exploration.links]
    }
    for page in exploration.pages:
        for lnk in page.links:
            seen.add(((lnk.text or "").strip().lower(), (lnk.url or "").strip().lower()))
    return len(seen)


def _count_total_forms(exploration: WebsiteExploration) -> int:
    seen = {
        ((frm.form_name or "").strip().lower(), (frm.page_url or exploration.url).strip().lower())
        for frm in exploration.forms
    }
    for page in exploration.pages:
        for frm in page.forms:
            seen.add(((frm.form_name or "").strip().lower(), (frm.page_url or page.url).strip().lower()))
    return len(seen)


def _exploration_provenance_stats(exploration: WebsiteExploration) -> dict[str, int]:
    """Compute compact non-binary evidence stats for exploration metadata."""
    counts = {"explicit_dom": 0, "provider_reported": 0, "inferred": 0, "unknown": 0}
    for page in exploration.pages:
        for h in page.heading_items:
            counts[h.tag_evidence] = counts.get(h.tag_evidence, 0) + 1
        for cb in page.checkbox_items:
            counts[cb.checked_evidence] = counts.get(cb.checked_evidence, 0) + 1
        for btn in page.buttons:
            counts[btn.tag_evidence] = counts.get(btn.tag_evidence, 0) + 1
        for frm in page.forms:
            for fld in frm.fields:
                counts[fld.name_evidence] = counts.get(fld.name_evidence, 0) + 1
        for fld in getattr(page, "inputs", []) or []:
            counts[fld.name_evidence] = counts.get(fld.name_evidence, 0) + 1
    return counts


class PersistenceRepository:
    """Transactional SQLAlchemy 2.0 repository for all TestPilot AI entities."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_dashboard_summary(self) -> DashboardSummaryResponse:
        """Return global persisted counts, grouped outcomes, and the five newest records."""
        total_projects = int(
            self.session.scalar(
                sa.select(sa.func.coalesce(sa.func.count(), 0)).select_from(Project)
            )
            or 0
        )
        total_explorations = int(
            self.session.scalar(
                sa.select(sa.func.coalesce(sa.func.count(), 0)).select_from(ExplorationRecord)
            )
            or 0
        )
        total_test_plans = int(
            self.session.scalar(
                sa.select(sa.func.coalesce(sa.func.count(), 0)).select_from(TestPlanRecord)
            )
            or 0
        )
        total_test_cases = int(
            self.session.scalar(
                sa.select(
                    sa.func.coalesce(sa.func.sum(TestPlanRecord.test_cases_count), 0)
                ).select_from(TestPlanRecord)
            )
            or 0
        )
        total_executions = int(
            self.session.scalar(
                sa.select(
                    sa.func.coalesce(sa.func.count(), 0)
                ).select_from(TestExecutionRecord)
            )
            or 0
        )

        execution_status_values = {"passed", "failed", "blocked", "partial", "error"}
        execution_counts = {name: 0 for name in (*execution_status_values, "other")}
        execution_groups = self.session.execute(
            sa.select(TestExecutionRecord.status, sa.func.count())
            .group_by(TestExecutionRecord.status)
        ).all()
        for status_value, count in execution_groups:
            key = status_value if status_value in execution_status_values else "other"
            execution_counts[key] += int(count)

        test_case_status_values = {"passed", "failed", "blocked", "skipped", "error"}
        test_case_counts = {name: 0 for name in (*test_case_status_values, "other")}
        case_outcomes = (
            sa.select(
                TestStepResultRecord.execution_record_id.label("execution_record_id"),
                TestStepResultRecord.test_id.label("test_id"),
                sa.func.min(TestStepResultRecord.test_status).label("test_status"),
            )
            .group_by(
                TestStepResultRecord.execution_record_id,
                TestStepResultRecord.test_id,
            )
            .subquery()
        )
        test_case_groups = self.session.execute(
            sa.select(case_outcomes.c.test_status, sa.func.count())
            .group_by(case_outcomes.c.test_status)
        ).all()
        for status_value, count in test_case_groups:
            key = status_value if status_value in test_case_status_values else "other"
            test_case_counts[key] += int(count)

        recent_explorations = list(
            self.session.scalars(
                sa.select(ExplorationRecord)
                .order_by(ExplorationRecord.created_at.desc(), ExplorationRecord.id.desc())
                .limit(5)
            ).all()
        )
        recent_executions = list(
            self.session.scalars(
                sa.select(TestExecutionRecord)
                .order_by(TestExecutionRecord.created_at.desc(), TestExecutionRecord.id.desc())
                .limit(5)
            ).all()
        )

        return DashboardSummaryResponse(
            total_projects=total_projects,
            total_explorations=total_explorations,
            total_test_plans=total_test_plans,
            total_test_cases=total_test_cases,
            total_executions=total_executions,
            execution_runs_by_status=DashboardExecutionRunCounts(**execution_counts),
            test_case_outcomes=DashboardTestCaseOutcomeCounts(**test_case_counts),
            recent_explorations=[
                self._to_exploration_summary_item(row) for row in recent_explorations
            ],
            recent_executions=[
                self._to_execution_history_item(row) for row in recent_executions
            ],
        )

    def get_or_create_project(self, url: str, *, name: str | None = None) -> Project:
        """Resolve an existing project by normalized origin or create it safely."""
        normalized_origin, hostname, root_base_url = normalize_project_origin(url)
        existing = self.session.scalar(
            sa.select(Project).where(Project.normalized_origin == normalized_origin)
        )
        if existing is not None:
            return existing

        project = Project(
            name=(name or hostname)[:200],
            base_url=root_base_url,
            normalized_origin=normalized_origin,
            hostname=hostname,
        )
        try:
            with self.session.begin_nested():
                self.session.add(project)
                self.session.flush()
            return project
        except IntegrityError:
            found = self.session.scalar(
                sa.select(Project).where(Project.normalized_origin == normalized_origin)
            )
            if found is not None:
                return found
            raise

    def _project_counts(self, project_ids: list[uuid.UUID]) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int], dict[uuid.UUID, int]]:
        if not project_ids:
            return {}, {}, {}
        exp_counts = dict(
            self.session.execute(
                sa.select(ExplorationRecord.project_id, sa.func.count())
                .where(ExplorationRecord.project_id.in_(project_ids))
                .group_by(ExplorationRecord.project_id)
            ).all()
        )
        plan_counts = dict(
            self.session.execute(
                sa.select(TestPlanRecord.project_id, sa.func.count())
                .where(TestPlanRecord.project_id.in_(project_ids))
                .group_by(TestPlanRecord.project_id)
            ).all()
        )
        exec_counts = dict(
            self.session.execute(
                sa.select(TestExecutionRecord.project_id, sa.func.count())
                .where(TestExecutionRecord.project_id.in_(project_ids))
                .group_by(TestExecutionRecord.project_id)
            ).all()
        )
        return exp_counts, plan_counts, exec_counts

    def _to_project_summary(
        self,
        project: Project,
        exp_count: int,
        plan_count: int,
        exec_count: int,
    ) -> ProjectSummary:
        return ProjectSummary(
            id=project.id,
            name=project.name,
            base_url=project.base_url,
            normalized_origin=project.normalized_origin,
            hostname=project.hostname,
            explorations_count=exp_count,
            test_plans_count=plan_count,
            executions_count=exec_count,
            created_at=project.created_at,
            updated_at=project.updated_at,
        )

    def list_projects(self, *, limit: int = 20, offset: int = 0) -> tuple[list[ProjectSummary], int]:
        total = int(self.session.scalar(sa.select(sa.func.count()).select_from(Project)) or 0)
        rows = list(
            self.session.scalars(
                sa.select(Project)
                .order_by(Project.created_at.desc(), Project.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        exp_counts, plan_counts, exec_counts = self._project_counts([r.id for r in rows])
        items = [
            self._to_project_summary(
                r,
                int(exp_counts.get(r.id, 0)),
                int(plan_counts.get(r.id, 0)),
                int(exec_counts.get(r.id, 0)),
            )
            for r in rows
        ]
        return items, total

    def get_project(self, project_id: uuid.UUID) -> ProjectDetail:
        project = self.session.get(Project, project_id)
        if project is None:
            raise RecordNotFoundError(f"Project '{project_id}' was not found.")
        exp_counts, plan_counts, exec_counts = self._project_counts([project.id])
        return ProjectDetail(
            **self._to_project_summary(
                project,
                int(exp_counts.get(project.id, 0)),
                int(plan_counts.get(project.id, 0)),
                int(exec_counts.get(project.id, 0)),
            ).model_dump()
        )

    def save_exploration(
        self,
        exploration: WebsiteExploration,
        *,
        scope: str,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        commit: bool = True,
    ) -> ExplorationRecord:
        """Validate and upsert a completed exploration alongside project & evidence metadata."""
        validate_completed_exploration(exploration)
        cleaned_scope = " ".join(scope.split())
        if len(cleaned_scope) < 2:
            raise PersistenceError("Scope must be at least 2 non-whitespace characters.", status_code=422)

        if exploration.exploration_id:
            exploration_id = validate_exploration_id(exploration.exploration_id)
        else:
            exploration_id = f"exp_{uuid4().hex[:16]}"
            exploration.exploration_id = exploration_id

        project = self.get_or_create_project(exploration.url)
        raw_payload = exploration.model_dump(mode="json")
        links_count = _count_total_links(exploration)
        forms_count = _count_total_forms(exploration)
        pages_count = len(exploration.pages)

        existing = self.session.scalar(
            sa.select(ExplorationRecord).where(ExplorationRecord.exploration_id == exploration_id)
        )
        now_ts = updated_at or utc_now()

        if existing is not None:
            existing.project_id = project.id
            existing.url = exploration.url
            existing.scope = cleaned_scope
            existing.status = exploration.status
            existing.inspection_performed = exploration.inspection_performed
            existing.authentication_required = exploration.authentication_required
            existing.pages_count = pages_count
            existing.links_count = links_count
            existing.forms_count = forms_count
            existing.run_id = exploration.run_id
            existing.steps_taken = exploration.steps_taken
            existing.duration_seconds = exploration.duration_seconds
            existing.raw_payload = raw_payload
            existing.updated_at = now_ts
            record = existing
            self.session.execute(
                sa.delete(EvidenceRecord).where(
                    EvidenceRecord.exploration_record_id == record.id,
                    EvidenceRecord.evidence_type == "exploration_snapshot",
                )
            )
        else:
            record = ExplorationRecord(
                project_id=project.id,
                exploration_id=exploration_id,
                url=exploration.url,
                scope=cleaned_scope,
                status=exploration.status,
                inspection_performed=exploration.inspection_performed,
                authentication_required=exploration.authentication_required,
                pages_count=pages_count,
                links_count=links_count,
                forms_count=forms_count,
                run_id=exploration.run_id,
                steps_taken=exploration.steps_taken,
                duration_seconds=exploration.duration_seconds,
                raw_payload=raw_payload,
                created_at=created_at or utc_now(),
                updated_at=now_ts,
            )
            self.session.add(record)
            self.session.flush()

        prov_stats = _exploration_provenance_stats(exploration)
        snapshot_evidence = EvidenceRecord(
            project_id=project.id,
            exploration_record_id=record.id,
            execution_record_id=None,
            evidence_type="exploration_snapshot",
            provenance="explicit_dom" if prov_stats["explicit_dom"] > 0 else "provider_reported",
            page_url=exploration.url,
            metadata_payload={
                "exploration_id": exploration_id,
                "pages_count": pages_count,
                "provenance_counts": prov_stats,
                "run_id": exploration.run_id,
            },
        )
        self.session.add(snapshot_evidence)

        if commit:
            self.session.commit()
            self.session.refresh(record)
        else:
            self.session.flush()

        logger.info(
            "Exploration persisted in database: exploration_id=%s hostname=%s status=%s pages=%d",
            record.exploration_id,
            project.hostname,
            record.status,
            record.pages_count,
        )
        return record

    def _find_exploration_row(self, identifier: str) -> ExplorationRecord:
        as_uuid = _parse_optional_uuid(identifier)
        if as_uuid is not None:
            row = self.session.get(ExplorationRecord, as_uuid)
            if row is not None:
                return row
        validated = validate_exploration_id(identifier)
        row = self.session.scalar(
            sa.select(ExplorationRecord).where(ExplorationRecord.exploration_id == validated)
        )
        if row is None:
            raise RecordNotFoundError(f"Exploration '{identifier}' was not found.")
        return row

    def get_exploration(self, identifier: str) -> ExplorationDetail:
        row = self._find_exploration_row(identifier)
        exploration = WebsiteExploration.model_validate(row.raw_payload)
        validate_completed_exploration(exploration)
        return ExplorationDetail(
            id=row.id,
            project_id=row.project_id,
            exploration_id=row.exploration_id,
            url=row.url,
            scope=row.scope,
            status=row.status,
            inspection_performed=row.inspection_performed,
            authentication_required=row.authentication_required,
            pages_count=row.pages_count,
            links_count=row.links_count,
            forms_count=row.forms_count,
            run_id=row.run_id,
            steps_taken=row.steps_taken,
            duration_seconds=row.duration_seconds,
            created_at=row.created_at,
            updated_at=row.updated_at,
            exploration=exploration,
        )

    def get_stored_exploration_record(self, identifier: str) -> StoredExplorationRecord:
        detail = self.get_exploration(identifier)
        return StoredExplorationRecord(
            exploration_id=detail.exploration_id,
            scope=detail.scope,
            saved_at=detail.created_at.isoformat(),
            exploration=detail.exploration,
        )

    def _to_exploration_summary_item(self, row: ExplorationRecord) -> ExplorationSummaryItem:
        return ExplorationSummaryItem(
            id=row.id,
            project_id=row.project_id,
            exploration_id=row.exploration_id,
            url=row.url,
            scope=row.scope,
            status=row.status,
            inspection_performed=row.inspection_performed,
            authentication_required=row.authentication_required,
            pages_count=row.pages_count,
            links_count=row.links_count,
            forms_count=row.forms_count,
            run_id=row.run_id,
            steps_taken=row.steps_taken,
            duration_seconds=row.duration_seconds,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def list_explorations(
        self,
        *,
        project_id: uuid.UUID | None = None,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ExplorationSummaryItem], int]:
        stmt = sa.select(ExplorationRecord)
        count_stmt = sa.select(sa.func.count()).select_from(ExplorationRecord)
        if project_id is not None:
            stmt = stmt.where(ExplorationRecord.project_id == project_id)
            count_stmt = count_stmt.where(ExplorationRecord.project_id == project_id)
        if status_filter is not None:
            cleaned_status = status_filter.strip().lower()
            if cleaned_status:
                stmt = stmt.where(ExplorationRecord.status == cleaned_status)
                count_stmt = count_stmt.where(ExplorationRecord.status == cleaned_status)

        total = int(self.session.scalar(count_stmt) or 0)
        rows = list(
            self.session.scalars(
                stmt.order_by(ExplorationRecord.created_at.desc(), ExplorationRecord.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return [self._to_exploration_summary_item(r) for r in rows], total

    def list_project_explorations(
        self,
        project_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ExplorationSummaryItem], int]:
        if self.session.get(Project, project_id) is None:
            raise RecordNotFoundError(f"Project '{project_id}' was not found.")

        total = int(
            self.session.scalar(
                sa.select(sa.func.count())
                .select_from(ExplorationRecord)
                .where(ExplorationRecord.project_id == project_id)
            )
            or 0
        )
        rows = list(
            self.session.scalars(
                sa.select(ExplorationRecord)
                .where(ExplorationRecord.project_id == project_id)
                .order_by(ExplorationRecord.created_at.desc(), ExplorationRecord.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return [self._to_exploration_summary_item(r) for r in rows], total

    def save_test_plan(
        self,
        test_plan: TestPlan,
        *,
        exploration_id: str | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        expected_updated_at: Any = _UNSET,
        commit: bool = True,
    ) -> TestPlanRecord:
        """Persist or upsert a TestPlan with optional CAS version check (linked to ExplorationRecord when exploration-backed)."""
        effective_exp_id = exploration_id or test_plan.exploration_id
        exploration_row: ExplorationRecord | None = None
        if effective_exp_id:
            validated_exp_id = validate_exploration_id(effective_exp_id)
            exploration_row = self._find_exploration_row(validated_exp_id)
            project_id = exploration_row.project_id
            if test_plan.exploration_id != validated_exp_id:
                test_plan = test_plan.model_copy(update={"exploration_id": validated_exp_id})
        else:
            project = self.get_or_create_project(test_plan.url)
            project_id = project.id
            validated_exp_id = None

        payload = test_plan.model_dump(mode="json")

        existing: TestPlanRecord | None = None
        if exploration_row is not None:
            # Lock ExplorationRecord before TestPlanRecord (same parent -> child order as save_execution)
            # so concurrent initial plan inserts or full-plan overwrites serialize cleanly on PostgreSQL.
            self.session.execute(
                sa.select(ExplorationRecord.id)
                .where(ExplorationRecord.id == exploration_row.id)
                .with_for_update()
            )
            existing = self.session.scalar(
                sa.select(TestPlanRecord)
                .where(TestPlanRecord.exploration_record_id == exploration_row.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )

        if expected_updated_at is not _UNSET:
            if expected_updated_at is None:
                if existing is not None:
                    raise ConcurrentModificationError(
                        f"Test plan '{validated_exp_id or ''}' was created concurrently; reload and retry."
                    )
            else:
                if existing is None or _to_utc(existing.updated_at) != _to_utc(expected_updated_at):
                    raise ConcurrentModificationError(
                        f"Test plan '{validated_exp_id or ''}' was modified concurrently; reload and retry."
                    )

        now_ts = (
            _to_utc(updated_at)
            if updated_at is not None
            else _next_monotonic_utc(existing.updated_at if existing is not None else None)
        )

        if existing is not None:
            existing.project_id = project_id
            existing.exploration_id = validated_exp_id
            existing.url = test_plan.url
            existing.scope = test_plan.scope
            existing.model = test_plan.model
            existing.inspection_performed = test_plan.inspection_performed
            existing.exploration_status = test_plan.exploration_status
            existing.status = test_plan.status
            existing.summary = test_plan.summary
            existing.test_cases_count = len(test_plan.test_cases)
            existing.plan_payload = payload
            existing.updated_at = now_ts
            record = existing
        else:
            record = TestPlanRecord(
                project_id=project_id,
                exploration_record_id=exploration_row.id if exploration_row else None,
                exploration_id=validated_exp_id,
                url=test_plan.url,
                scope=test_plan.scope,
                model=test_plan.model,
                inspection_performed=test_plan.inspection_performed,
                exploration_status=test_plan.exploration_status,
                status=test_plan.status,
                summary=test_plan.summary,
                test_cases_count=len(test_plan.test_cases),
                plan_payload=payload,
                created_at=created_at or utc_now(),
                updated_at=now_ts,
            )
            self.session.add(record)

        try:
            if commit:
                self.session.commit()
                self.session.refresh(record)
            else:
                self.session.flush()
        except IntegrityError as exc:
            if commit:
                self.session.rollback()
            if expected_updated_at is not _UNSET:
                raise ConcurrentModificationError(
                    f"Test plan '{validated_exp_id or ''}' was created concurrently; reload and retry."
                ) from exc
            raise

        logger.info(
            "TestPlan persisted in database: plan_id=%s exploration_id=%s test_cases=%d",
            record.id,
            record.exploration_id or "none",
            record.test_cases_count,
        )
        return record

    def _to_plan_detail(self, row: TestPlanRecord) -> TestPlanDetail:
        plan = TestPlan.model_validate(row.plan_payload)
        return TestPlanDetail(
            id=row.id,
            project_id=row.project_id,
            exploration_record_id=row.exploration_record_id,
            exploration_id=row.exploration_id,
            url=row.url,
            scope=row.scope,
            model=row.model,
            inspection_performed=row.inspection_performed,
            exploration_status=row.exploration_status,
            status=row.status,
            summary=row.summary,
            test_cases_count=row.test_cases_count,
            created_at=row.created_at,
            updated_at=row.updated_at,
            test_plan=plan,
        )

    def _find_test_plan_row(self, identifier: str) -> TestPlanRecord:
        as_uuid = _parse_optional_uuid(identifier)
        if as_uuid is not None:
            row = self.session.get(TestPlanRecord, as_uuid)
            if row is not None:
                return row
        validated_exp = validate_exploration_id(identifier)
        row = self.session.scalar(
            sa.select(TestPlanRecord).where(TestPlanRecord.exploration_id == validated_exp)
        )
        if row is None:
            raise RecordNotFoundError(
                f"No saved test plan found for '{identifier}'. Generate a test plan first."
            )
        return row

    def get_test_plan(self, identifier: str) -> TestPlanDetail:
        row = self._find_test_plan_row(identifier)
        return self._to_plan_detail(row)

    def get_optional_test_plan_updated_at(self, exploration_id: str) -> datetime | None:
        """Return the current updated_at timestamp of the saved TestPlanRecord for an exploration, or None."""
        validated_exp = validate_exploration_id(exploration_id)
        return self.session.scalar(
            sa.select(TestPlanRecord.updated_at).where(
                TestPlanRecord.exploration_id == validated_exp
            )
        )

    def get_stored_test_plan_record(self, exploration_id: str) -> StoredTestPlanRecord:
        detail = self.get_test_plan(exploration_id)
        return StoredTestPlanRecord(
            exploration_id=detail.exploration_id or exploration_id,
            saved_at=detail.created_at.isoformat(),
            updated_at=detail.updated_at.isoformat(),
            test_plan=detail.test_plan,
        )

    def list_test_plans(
        self,
        *,
        project_id: uuid.UUID | None = None,
        exploration_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[TestPlanSummaryItem], int]:
        stmt = sa.select(TestPlanRecord)
        count_stmt = sa.select(sa.func.count()).select_from(TestPlanRecord)
        if project_id is not None:
            stmt = stmt.where(TestPlanRecord.project_id == project_id)
            count_stmt = count_stmt.where(TestPlanRecord.project_id == project_id)
        if exploration_id is not None:
            validated_exp = validate_exploration_id(exploration_id)
            stmt = stmt.where(TestPlanRecord.exploration_id == validated_exp)
            count_stmt = count_stmt.where(TestPlanRecord.exploration_id == validated_exp)

        total = int(self.session.scalar(count_stmt) or 0)
        rows = list(
            self.session.scalars(
                stmt.order_by(TestPlanRecord.created_at.desc(), TestPlanRecord.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        items = [
            TestPlanSummaryItem(
                id=r.id,
                project_id=r.project_id,
                exploration_record_id=r.exploration_record_id,
                exploration_id=r.exploration_id,
                url=r.url,
                scope=r.scope,
                model=r.model,
                inspection_performed=r.inspection_performed,
                exploration_status=r.exploration_status,
                status=r.status,
                summary=r.summary,
                test_cases_count=r.test_cases_count,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ]
        return items, total

    def save_execution(
        self,
        summary: ExecutionSummary,
        *,
        commit: bool = True,
    ) -> TestExecutionRecord:
        """Persist or upsert an ExecutionSummary, its step results, screenshot/evidence metadata, and verified statuses."""
        exp_row = self._find_exploration_row(summary.exploration_id)
        # Lock ExplorationRecord before TestPlanRecord (consistent parent -> child lock order)
        # so both execution timestamps and TestPlanRecord verification updates stay race-free on PostgreSQL.
        self.session.execute(
            sa.select(ExplorationRecord.id)
            .where(ExplorationRecord.id == exp_row.id)
            .with_for_update()
        )
        plan_row = self.session.scalar(
            sa.select(TestPlanRecord)
            .where(TestPlanRecord.exploration_record_id == exp_row.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        overall_status = _derive_execution_status(summary)
        latest_existing_ts = self.session.scalar(
            sa.select(sa.func.max(TestExecutionRecord.updated_at)).where(
                TestExecutionRecord.exploration_record_id == exp_row.id
            )
        )
        now_ts = _next_monotonic_utc(
            latest_existing_ts,
            plan_row.updated_at if plan_row is not None else None,
        )

        existing = self.session.scalar(
            sa.select(TestExecutionRecord).where(
                TestExecutionRecord.execution_id == summary.execution_id
            )
        )
        if existing is not None:
            existing.project_id = exp_row.project_id
            existing.exploration_record_id = exp_row.id
            existing.test_plan_record_id = plan_row.id if plan_row else None
            existing.exploration_id = summary.exploration_id
            existing.url = summary.url
            existing.requested_test_ids = list(summary.requested_test_ids)
            existing.status = overall_status
            existing.total_requested = summary.total_requested
            existing.attempted_count = summary.attempted_count
            existing.completed_count = summary.completed_count
            existing.executed_count = summary.executed_count
            existing.passed_count = summary.passed_count
            existing.failed_count = summary.failed_count
            existing.assertion_failure_count = summary.assertion_failure_count
            existing.blocked_count = summary.blocked_count
            existing.automation_error_count = summary.automation_error_count
            existing.executed_assertions_count = summary.executed_assertions_count
            existing.skipped_or_unsupported_assertions_count = (
                summary.skipped_or_unsupported_assertions_count
            )
            existing.event_loop_class = summary.event_loop_class
            existing.total_duration_ms = summary.total_duration_ms
            existing.updated_at = now_ts
            exec_row = existing
            self.session.execute(
                sa.delete(TestStepResultRecord).where(
                    TestStepResultRecord.execution_record_id == exec_row.id
                )
            )
            self.session.execute(
                sa.delete(EvidenceRecord).where(
                    EvidenceRecord.execution_record_id == exec_row.id
                )
            )
        else:
            exec_row = TestExecutionRecord(
                project_id=exp_row.project_id,
                exploration_record_id=exp_row.id,
                test_plan_record_id=plan_row.id if plan_row else None,
                execution_id=summary.execution_id,
                exploration_id=summary.exploration_id,
                url=summary.url,
                requested_test_ids=list(summary.requested_test_ids),
                status=overall_status,
                total_requested=summary.total_requested,
                attempted_count=summary.attempted_count,
                completed_count=summary.completed_count,
                executed_count=summary.executed_count,
                passed_count=summary.passed_count,
                failed_count=summary.failed_count,
                assertion_failure_count=summary.assertion_failure_count,
                blocked_count=summary.blocked_count,
                automation_error_count=summary.automation_error_count,
                executed_assertions_count=summary.executed_assertions_count,
                skipped_or_unsupported_assertions_count=(
                    summary.skipped_or_unsupported_assertions_count
                ),
                event_loop_class=summary.event_loop_class,
                total_duration_ms=summary.total_duration_ms,
                created_at=now_ts,
                updated_at=now_ts,
            )
            self.session.add(exec_row)
            self.session.flush()

        seen_evidence_test_ids: set[str] = set()
        for case_idx, tc_res in enumerate(summary.results):
            steps_to_write = list(tc_res.step_results)
            if not steps_to_write:
                steps_to_write = [
                    TestStepResult(
                        step_number=1,
                        instruction=tc_res.title,
                        action="summary",
                        target=tc_res.page_url,
                        status="blocked" if tc_res.status == "blocked" else "error" if tc_res.status == "error" else tc_res.status,
                        expected=tc_res.expected_summary,
                        actual=tc_res.actual_summary,
                        duration_ms=tc_res.duration_ms,
                        error=tc_res.error_details,
                    )
                ]

            for step in steps_to_write:
                self.session.add(
                    TestStepResultRecord(
                        execution_record_id=exec_row.id,
                        case_order=case_idx,
                        test_id=tc_res.test_id,
                        test_title=tc_res.title,
                        page_url=tc_res.page_url,
                        execution_readiness=tc_res.execution_readiness,
                        test_status=tc_res.status,
                        verification_status=tc_res.verification_status,
                        executed=tc_res.executed,
                        attempted=tc_res.attempted,
                        completed=tc_res.completed,
                        test_duration_ms=tc_res.duration_ms,
                        failure_origin=tc_res.failure_origin,
                        failure_classification=tc_res.failure_classification,
                        actual_summary=tc_res.actual_summary,
                        expected_summary=tc_res.expected_summary,
                        screenshot_path=tc_res.screenshot_path,
                        test_error_details=tc_res.error_details,
                        executed_assertions=list(tc_res.executed_assertions),
                        skipped_or_unsupported_assertions=list(tc_res.skipped_or_unsupported_assertions),
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action=step.action,
                        target=step.target,
                        status=step.status,
                        expected=step.expected,
                        actual=step.actual,
                        duration_ms=step.duration_ms,
                        error=step.error,
                        error_category=step.error_category,
                    )
                )

            if tc_res.test_id not in seen_evidence_test_ids:
                seen_evidence_test_ids.add(tc_res.test_id)
                base_metadata: dict[str, Any] = {
                    "status": tc_res.status,
                    "verification_status": tc_res.verification_status,
                    "failure_origin": tc_res.failure_origin,
                    "failure_classification": tc_res.failure_classification,
                    "error_details": tc_res.error_details,
                    "executed": tc_res.executed,
                    "completed": tc_res.completed,
                    "executed_assertions": tc_res.executed_assertions,
                }
                if tc_res.screenshot_error:
                    base_metadata["screenshot_error"] = tc_res.screenshot_error

                if tc_res.screenshot_path:
                    shot_path = Path(tc_res.screenshot_path)
                    file_size: int | None = None
                    if shot_path.is_file():
                        try:
                            file_size = shot_path.stat().st_size
                        except OSError:
                            file_size = None
                    self.session.add(
                        EvidenceRecord(
                            project_id=exp_row.project_id,
                            exploration_record_id=exp_row.id,
                            execution_record_id=exec_row.id,
                            test_id=tc_res.test_id,
                            evidence_type="failure_screenshot",
                            provenance="runtime_artifact",
                            page_url=tc_res.page_url,
                            artifact_path=tc_res.screenshot_path,
                            mime_type="image/png",
                            file_size_bytes=file_size,
                            metadata_payload=base_metadata,
                        )
                    )
                else:
                    self.session.add(
                        EvidenceRecord(
                            project_id=exp_row.project_id,
                            exploration_record_id=exp_row.id,
                            execution_record_id=exec_row.id,
                            test_id=tc_res.test_id,
                            evidence_type="execution_outcome",
                            provenance="runtime_artifact",
                            page_url=tc_res.page_url,
                            metadata_payload=base_metadata,
                        )
                    )

        if plan_row is not None:
            completed_statuses = {
                res.test_id: res.verification_status
                for res in summary.results
                if res.completed and res.status in {"passed", "failed"}
            }
            if completed_statuses:
                current_plan = TestPlan.model_validate(plan_row.plan_payload)
                updated_cases = [
                    tc.model_copy(update={"verification_status": completed_statuses[tc.test_id]})
                    if tc.test_id in completed_statuses
                    else tc
                    for tc in current_plan.test_cases
                ]
                updated_plan = current_plan.model_copy(update={"test_cases": updated_cases})
                plan_row.plan_payload = updated_plan.model_dump(mode="json")
                plan_row.updated_at = now_ts

        if commit:
            self.session.commit()
            self.session.refresh(exec_row)
        else:
            self.session.flush()

        logger.info(
            "Execution persisted in database: execution_id=%s exploration_id=%s status=%s passed=%d failed=%d blocked=%d errors=%d",
            exec_row.execution_id,
            exec_row.exploration_id,
            exec_row.status,
            exec_row.passed_count,
            exec_row.failed_count,
            exec_row.blocked_count,
            exec_row.automation_error_count,
        )
        return exec_row

    def _to_execution_history_item(self, row: TestExecutionRecord) -> ExecutionHistoryItem:
        return ExecutionHistoryItem(
            id=row.id,
            project_id=row.project_id,
            exploration_record_id=row.exploration_record_id,
            test_plan_record_id=row.test_plan_record_id,
            execution_id=row.execution_id,
            exploration_id=row.exploration_id,
            url=row.url,
            status=row.status,
            requested_test_ids=list(row.requested_test_ids),
            total_requested=row.total_requested,
            attempted_count=row.attempted_count,
            completed_count=row.completed_count,
            executed_count=row.executed_count,
            passed_count=row.passed_count,
            failed_count=row.failed_count,
            assertion_failure_count=row.assertion_failure_count,
            blocked_count=row.blocked_count,
            automation_error_count=row.automation_error_count,
            executed_assertions_count=row.executed_assertions_count,
            skipped_or_unsupported_assertions_count=row.skipped_or_unsupported_assertions_count,
            event_loop_class=row.event_loop_class,
            total_duration_ms=row.total_duration_ms,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def list_executions(
        self,
        *,
        project_id: uuid.UUID | None = None,
        exploration_id: str | None = None,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ExecutionHistoryItem], int]:
        stmt = sa.select(TestExecutionRecord)
        count_stmt = sa.select(sa.func.count()).select_from(TestExecutionRecord)
        if project_id is not None:
            stmt = stmt.where(TestExecutionRecord.project_id == project_id)
            count_stmt = count_stmt.where(TestExecutionRecord.project_id == project_id)
        if exploration_id is not None:
            validated_exp = validate_exploration_id(exploration_id)
            stmt = stmt.where(TestExecutionRecord.exploration_id == validated_exp)
            count_stmt = count_stmt.where(TestExecutionRecord.exploration_id == validated_exp)
        if status_filter:
            cleaned_status = status_filter.strip().lower()
            stmt = stmt.where(TestExecutionRecord.status == cleaned_status)
            count_stmt = count_stmt.where(TestExecutionRecord.status == cleaned_status)

        total = int(self.session.scalar(count_stmt) or 0)
        rows = list(
            self.session.scalars(
                stmt.order_by(TestExecutionRecord.created_at.desc(), TestExecutionRecord.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return [self._to_execution_history_item(r) for r in rows], total

    def get_execution(self, identifier: str) -> ExecutionDetail:
        as_uuid = _parse_optional_uuid(identifier)
        stmt = (
            sa.select(TestExecutionRecord)
            .options(
                selectinload(TestExecutionRecord.step_results),
                selectinload(TestExecutionRecord.evidence_items),
            )
        )
        row: TestExecutionRecord | None = None
        if as_uuid is not None:
            row = self.session.scalar(stmt.where(TestExecutionRecord.id == as_uuid))
        if row is None:
            cleaned = validate_exploration_id(identifier)
            row = self.session.scalar(stmt.where(TestExecutionRecord.execution_id == cleaned))
        if row is None:
            raise RecordNotFoundError(f"Execution '{identifier}' was not found.")

        evidence_screenshot_errors: dict[str, str] = {}
        for ev in getattr(row, "evidence_items", []) or []:
            meta = ev.metadata_payload if isinstance(ev.metadata_payload, dict) else {}
            err = meta.get("screenshot_error")
            if isinstance(err, str) and err and ev.test_id not in evidence_screenshot_errors:
                evidence_screenshot_errors[ev.test_id] = err

        grouped: dict[tuple[int, str], list[TestStepResultRecord]] = {}
        for step_row in sorted(row.step_results, key=lambda s: (s.case_order, s.step_number)):
            grouped.setdefault((step_row.case_order, step_row.test_id), []).append(step_row)

        results: list[TestExecutionResult] = []
        for (_order, _tid), step_rows in grouped.items():
            head = step_rows[0]
            step_models = [
                TestStepResult(
                    step_number=sr.step_number,
                    instruction=sr.instruction,
                    action=sr.action,
                    target=sr.target,
                    status=sr.status,  # type: ignore[arg-type]
                    expected=sr.expected,
                    actual=sr.actual,
                    duration_ms=sr.duration_ms,
                    error=sr.error,
                    error_category=sr.error_category,  # type: ignore[arg-type]
                )
                for sr in step_rows
            ]
            results.append(
                TestExecutionResult(
                    test_id=head.test_id,
                    title=head.test_title,
                    page_url=head.page_url,
                    execution_readiness=head.execution_readiness,  # type: ignore[arg-type]
                    executed=head.executed,
                    attempted=head.attempted,
                    completed=head.completed,
                    status=head.test_status,  # type: ignore[arg-type]
                    verification_status=head.verification_status,  # type: ignore[arg-type]
                    duration_ms=head.test_duration_ms,
                    step_results=step_models,
                    executed_assertions=list(head.executed_assertions),
                    skipped_or_unsupported_assertions=list(head.skipped_or_unsupported_assertions),
                    actual_summary=head.actual_summary,
                    expected_summary=head.expected_summary,
                    screenshot_path=head.screenshot_path,
                    screenshot_error=evidence_screenshot_errors.get(head.test_id),
                    error_details=head.test_error_details,
                    failure_origin=head.failure_origin,  # type: ignore[arg-type]
                    failure_classification=head.failure_classification,  # type: ignore[arg-type]
                )
            )

        summary = ExecutionSummary(
            execution_id=row.execution_id,
            exploration_id=row.exploration_id,
            url=row.url,
            requested_test_ids=list(row.requested_test_ids),
            total_requested=row.total_requested,
            attempted_count=row.attempted_count,
            completed_count=row.completed_count,
            executed_count=row.executed_count,
            passed_count=row.passed_count,
            failed_count=row.failed_count,
            assertion_failure_count=row.assertion_failure_count,
            blocked_count=row.blocked_count,
            automation_error_count=row.automation_error_count,
            executed_assertions_count=row.executed_assertions_count,
            skipped_or_unsupported_assertions_count=row.skipped_or_unsupported_assertions_count,
            event_loop_class=row.event_loop_class,
            total_duration_ms=row.total_duration_ms,
            results=results,
        )
        evidence_items = [
            self._to_evidence_metadata_item(ev)
            for ev in sorted(row.evidence_items, key=lambda e: e.created_at)
        ]
        history_item = self._to_execution_history_item(row)
        return ExecutionDetail(
            **history_item.model_dump(),
            summary=summary,
            evidence=evidence_items,
        )

    def _to_evidence_metadata_item(self, ev: EvidenceRecord) -> EvidenceMetadataItem:
        return EvidenceMetadataItem(
            id=ev.id,
            project_id=ev.project_id,
            exploration_record_id=ev.exploration_record_id,
            execution_record_id=ev.execution_record_id,
            test_id=ev.test_id,
            evidence_type=ev.evidence_type,
            provenance=ev.provenance,
            page_url=ev.page_url,
            artifact_path=ev.artifact_path,
            mime_type=ev.mime_type,
            file_size_bytes=ev.file_size_bytes,
            metadata_payload=dict(ev.metadata_payload or {}),
            created_at=ev.created_at,
        )

    def get_execution_evidence(
        self,
        execution_identifier: str,
        evidence_id: uuid.UUID | str,
    ) -> EvidenceMetadataItem:
        """Retrieve a single EvidenceRecord scoped strictly to the requested execution."""
        ev_uuid = (
            evidence_id
            if isinstance(evidence_id, uuid.UUID)
            else _parse_optional_uuid(evidence_id)
        )
        if ev_uuid is None:
            raise PersistenceError(
                "Invalid evidence_id format; expected UUID.",
                status_code=422,
            )

        exec_uuid = _parse_optional_uuid(execution_identifier)
        exec_row_id: uuid.UUID | None = None
        if exec_uuid is not None:
            exec_row_id = self.session.scalar(
                sa.select(TestExecutionRecord.id).where(TestExecutionRecord.id == exec_uuid)
            )
        if exec_row_id is None:
            cleaned_exec_id = validate_exploration_id(execution_identifier)
            exec_row_id = self.session.scalar(
                sa.select(TestExecutionRecord.id).where(
                    TestExecutionRecord.execution_id == cleaned_exec_id
                )
            )
        if exec_row_id is None:
            raise RecordNotFoundError(f"Execution '{execution_identifier}' was not found.")

        ev_row = self.session.scalar(
            sa.select(EvidenceRecord).where(
                EvidenceRecord.id == ev_uuid,
                EvidenceRecord.execution_record_id == exec_row_id,
            )
        )
        if ev_row is None:
            raise RecordNotFoundError(
                f"Evidence '{ev_uuid}' was not found for execution '{execution_identifier}'."
            )
        return self._to_evidence_metadata_item(ev_row)

    def get_test_plan_record_by_uuid(self, plan_id: str) -> TestPlanRecord:
        """Strictly resolve a TestPlanRecord by its primary UUID (never by exploration_id)."""
        as_uuid = _parse_optional_uuid(plan_id)
        if as_uuid is None:
            raise PersistenceError(
                "test_plan_id must be an exact test plan UUID in PostgreSQL mode.",
                status_code=422,
            )
        row = self.session.get(TestPlanRecord, as_uuid)
        if row is None:
            raise RecordNotFoundError(
                f"No saved test plan found for test_plan_id '{plan_id}'."
            )
        return row

    def resolve_plan_execution_outcomes(
        self,
        plan_row: TestPlanRecord,
        *,
        execution_id: str | None = None,
    ) -> dict[str, tuple[str, str | None]]:
        """
        Resolve the latest known execution outcome `(test_status, error_details)` independently
        for every `test_id` across executions belonging to `plan_row.id`.
        """
        outcomes: dict[str, tuple[str, str | None]] = {}
        if execution_id is not None:
            cleaned_exec_id = execution_id.strip()
            exec_row = self.session.scalar(
                sa.select(TestExecutionRecord)
                .options(selectinload(TestExecutionRecord.step_results))
                .where(TestExecutionRecord.execution_id == cleaned_exec_id)
            )
            if exec_row is None:
                raise RecordNotFoundError(f"Execution '{cleaned_exec_id}' was not found.")
            if exec_row.test_plan_record_id != plan_row.id:
                raise PersistenceError(
                    f"Execution '{cleaned_exec_id}' does not belong to test_plan_id '{plan_row.id}'.",
                    status_code=422,
                )
            exec_rows = [exec_row]
        else:
            exec_rows = list(
                self.session.scalars(
                    sa.select(TestExecutionRecord)
                    .options(selectinload(TestExecutionRecord.step_results))
                    .where(TestExecutionRecord.test_plan_record_id == plan_row.id)
                    .order_by(
                        TestExecutionRecord.updated_at.desc(),
                        TestExecutionRecord.created_at.desc(),
                        TestExecutionRecord.execution_id.desc(),
                        TestExecutionRecord.id.desc(),
                    )
                ).all()
            )

        for exec_row in exec_rows:
            for step_row in sorted(exec_row.step_results, key=lambda r: (r.test_id, r.step_number)):
                if step_row.test_id not in outcomes:
                    outcomes[step_row.test_id] = (step_row.test_status, step_row.test_error_details)
        return outcomes

    def update_test_plan_cas(
        self,
        plan_id: uuid.UUID,
        updated_plan: TestPlan,
        *,
        expected_updated_at: datetime,
        commit: bool = True,
    ) -> TestPlanRecord:
        """Atomically update a saved TestPlanRecord using conditional updated_at CAS."""
        payload = updated_plan.model_dump(mode="json")
        next_updated_at = _next_monotonic_utc(expected_updated_at)

        stmt = (
            sa.update(TestPlanRecord)
            .where(
                TestPlanRecord.id == plan_id,
                TestPlanRecord.updated_at == expected_updated_at,
            )
            .values(
                url=updated_plan.url,
                scope=updated_plan.scope,
                model=updated_plan.model,
                inspection_performed=updated_plan.inspection_performed,
                exploration_status=updated_plan.exploration_status,
                status=updated_plan.status,
                summary=updated_plan.summary,
                test_cases_count=len(updated_plan.test_cases),
                plan_payload=payload,
                updated_at=next_updated_at,
            )
        )
        result = self.session.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) != 1:
            if commit:
                self.session.rollback()
            raise ConcurrentModificationError(
                f"Test plan '{plan_id}' was modified concurrently; reload and retry regeneration."
            )

        self.session.expire_all()
        if commit:
            self.session.commit()
        else:
            self.session.flush()

        refreshed = self.session.get(TestPlanRecord, plan_id)
        if refreshed is None:
            raise RecordNotFoundError(f"Test plan '{plan_id}' disappeared after update.")
        self.session.refresh(refreshed)
        return refreshed

    def verify_test_plan_version(
        self,
        plan_id: uuid.UUID,
        *,
        expected_updated_at: datetime,
    ) -> None:
        """Verify without mutating that `TestPlanRecord.updated_at` still equals `expected_updated_at`."""
        current_ts = self.session.scalar(
            sa.select(TestPlanRecord.updated_at).where(TestPlanRecord.id == plan_id)
        )
        if current_ts is None:
            raise RecordNotFoundError(f"Test plan '{plan_id}' no longer exists.")
        cur_cmp = current_ts.replace(tzinfo=None) if current_ts.tzinfo is not None else current_ts
        exp_cmp = (
            expected_updated_at.replace(tzinfo=None)
            if expected_updated_at.tzinfo is not None
            else expected_updated_at
        )
        if cur_cmp != exp_cmp:
            raise ConcurrentModificationError(
                f"Test plan '{plan_id}' was modified concurrently; reload and retry regeneration."
            )
