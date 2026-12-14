"""Pydantic response schemas for PostgreSQL read APIs and pagination."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.exploration import WebsiteExploration
from app.schemas.test import ExecutionSummary, TestPlan


class ProjectSummary(BaseModel):
    """Summary metadata for a tested website project."""

    id: UUID
    name: str
    base_url: str
    normalized_origin: str
    hostname: str
    explorations_count: int = 0
    test_plans_count: int = 0
    executions_count: int = 0
    created_at: datetime
    updated_at: datetime


class ProjectDetail(ProjectSummary):
    """Detailed project view (currently same fields cleanly extensible)."""


class ExplorationSummaryItem(BaseModel):
    """Summary metadata for a stored exploration record."""

    id: UUID
    project_id: UUID
    exploration_id: str
    url: str
    scope: str
    status: str
    inspection_performed: bool
    authentication_required: bool
    pages_count: int
    links_count: int
    forms_count: int
    run_id: str | None = None
    steps_taken: int | None = None
    duration_seconds: float | None = None
    created_at: datetime
    updated_at: datetime


class ExplorationDetail(ExplorationSummaryItem):
    """Full stored exploration record including validated WebsiteExploration payload."""

    exploration: WebsiteExploration


class TestPlanSummaryItem(BaseModel):
    """Summary metadata for a stored generated TestPlan."""

    id: UUID
    project_id: UUID
    exploration_record_id: UUID | None = None
    exploration_id: str | None = None
    url: str
    scope: str
    model: str
    inspection_performed: bool
    exploration_status: str | None = None
    status: str
    summary: str
    test_cases_count: int
    created_at: datetime
    updated_at: datetime


class TestPlanDetail(TestPlanSummaryItem):
    """Full stored test plan record including validated TestPlan payload."""

    test_plan: TestPlan


class EvidenceMetadataItem(BaseModel):
    """Metadata describing persisted execution/exploration evidence without binary blobs."""

    id: UUID
    project_id: UUID
    exploration_record_id: UUID | None = None
    execution_record_id: UUID | None = None
    test_id: str | None = None
    evidence_type: str
    provenance: str
    page_url: str | None = None
    artifact_path: str | None = None
    mime_type: str | None = None
    file_size_bytes: int | None = None
    metadata_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ExecutionHistoryItem(BaseModel):
    """Summary metadata for a stored Playwright execution run."""

    id: UUID
    project_id: UUID
    exploration_record_id: UUID
    test_plan_record_id: UUID | None = None
    execution_id: str
    exploration_id: str
    url: str
    status: str
    requested_test_ids: list[str]
    total_requested: int
    attempted_count: int
    completed_count: int
    executed_count: int
    passed_count: int
    failed_count: int
    assertion_failure_count: int
    blocked_count: int
    automation_error_count: int
    executed_assertions_count: int
    skipped_or_unsupported_assertions_count: int
    event_loop_class: str | None = None
    total_duration_ms: float
    created_at: datetime
    updated_at: datetime


class ExecutionDetail(ExecutionHistoryItem):
    """Full persisted Playwright execution including step-by-step results and evidence."""

    summary: ExecutionSummary
    evidence: list[EvidenceMetadataItem] = Field(default_factory=list)


class DashboardExecutionRunCounts(BaseModel):
    """Global execution-run counts grouped by persisted run status."""

    passed: int = 0
    failed: int = 0
    blocked: int = 0
    partial: int = 0
    error: int = 0
    other: int = 0


class DashboardTestCaseOutcomeCounts(BaseModel):
    """Global test-case outcomes recorded by execution runs."""

    passed: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    error: int = 0
    other: int = 0


class DashboardSummaryResponse(BaseModel):
    """Global persisted statistics and the most recent exploration/execution records."""

    total_projects: int
    total_explorations: int
    total_test_plans: int
    total_test_cases: int
    total_executions: int
    execution_runs_by_status: DashboardExecutionRunCounts
    test_case_outcomes: DashboardTestCaseOutcomeCounts
    recent_explorations: list[ExplorationSummaryItem]
    recent_executions: list[ExecutionHistoryItem]


class PaginatedProjectsResponse(BaseModel):
    items: list[ProjectSummary]
    total: int
    limit: int
    offset: int
    has_more: bool


class PaginatedExplorationsResponse(BaseModel):
    items: list[ExplorationSummaryItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class PaginatedTestPlansResponse(BaseModel):
    items: list[TestPlanSummaryItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class PaginatedExecutionsResponse(BaseModel):
    items: list[ExecutionHistoryItem]
    total: int
    limit: int
    offset: int
    has_more: bool
