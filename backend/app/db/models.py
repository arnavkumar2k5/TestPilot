"""SQLAlchemy 2.0 ORM models for TestPilot AI PostgreSQL persistence."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONBType, TimestampMixin, utc_now


class Project(TimestampMixin, Base):
    """Tested website project identified uniquely by normalized origin."""

    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    base_url: Mapped[str] = mapped_column(sa.String(2048), nullable=False)
    normalized_origin: Mapped[str] = mapped_column(
        sa.String(512),
        nullable=False,
        unique=True,
        index=True,
    )
    hostname: Mapped[str] = mapped_column(sa.String(255), nullable=False, index=True)

    explorations: Mapped[list[ExplorationRecord]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    test_plans: Mapped[list[TestPlanRecord]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    executions: Mapped[list[TestExecutionRecord]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    evidence_items: Mapped[list[EvidenceRecord]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ExplorationRecord(TimestampMixin, Base):
    """Persisted read-only TinyFish exploration snapshot."""

    __tablename__ = "explorations"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exploration_id: Mapped[str] = mapped_column(
        sa.String(64),
        nullable=False,
        unique=True,
        index=True,
    )
    url: Mapped[str] = mapped_column(sa.String(2048), nullable=False)
    scope: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False, index=True)
    inspection_performed: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    authentication_required: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    pages_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    links_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    forms_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    run_id: Mapped[str | None] = mapped_column(sa.String(128), nullable=True)
    steps_taken: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONBType, nullable=False)

    project: Mapped[Project] = relationship(back_populates="explorations")
    test_plans: Mapped[list[TestPlanRecord]] = relationship(
        back_populates="exploration",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    executions: Mapped[list[TestExecutionRecord]] = relationship(
        back_populates="exploration",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    evidence_items: Mapped[list[EvidenceRecord]] = relationship(
        back_populates="exploration",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class TestPlanRecord(TimestampMixin, Base):
    """Persisted Gemini-generated proposed or verification-updated TestPlan."""

    __tablename__ = "test_plans"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exploration_record_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("explorations.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
        index=True,
    )
    exploration_id: Mapped[str | None] = mapped_column(
        sa.String(64),
        nullable=True,
        index=True,
    )
    url: Mapped[str] = mapped_column(sa.String(2048), nullable=False)
    scope: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    model: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    inspection_performed: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    exploration_status: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False, default="proposed")
    summary: Mapped[str] = mapped_column(sa.Text, nullable=False)
    test_cases_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    plan_payload: Mapped[dict[str, Any]] = mapped_column(JSONBType, nullable=False)

    project: Mapped[Project] = relationship(back_populates="test_plans")
    exploration: Mapped[ExplorationRecord | None] = relationship(back_populates="test_plans")
    executions: Mapped[list[TestExecutionRecord]] = relationship(back_populates="test_plan")


class TestExecutionRecord(TimestampMixin, Base):
    """Persisted Playwright execution run summary."""

    __tablename__ = "test_executions"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exploration_record_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("explorations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    test_plan_record_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("test_plans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_id: Mapped[str] = mapped_column(
        sa.String(64),
        nullable=False,
        unique=True,
        index=True,
    )
    exploration_id: Mapped[str] = mapped_column(sa.String(64), nullable=False, index=True)
    url: Mapped[str] = mapped_column(sa.String(2048), nullable=False)
    requested_test_ids: Mapped[list[str]] = mapped_column(JSONBType, nullable=False)
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False, index=True)
    total_requested: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    attempted_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    completed_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    executed_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    passed_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    assertion_failure_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    blocked_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    automation_error_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    executed_assertions_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    skipped_or_unsupported_assertions_count: Mapped[int] = mapped_column(
        sa.Integer,
        nullable=False,
        default=0,
    )
    event_loop_class: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)
    total_duration_ms: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)

    project: Mapped[Project] = relationship(back_populates="executions")
    exploration: Mapped[ExplorationRecord] = relationship(back_populates="executions")
    test_plan: Mapped[TestPlanRecord | None] = relationship(back_populates="executions")
    step_results: Mapped[list[TestStepResultRecord]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: (TestStepResultRecord.case_order, TestStepResultRecord.step_number),
    )
    evidence_items: Mapped[list[EvidenceRecord]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class TestStepResultRecord(Base):
    """Normalized per-test and per-step result within a Playwright execution run."""

    __tablename__ = "test_step_results"
    __table_args__ = (
        sa.UniqueConstraint(
            "execution_record_id",
            "test_id",
            "step_number",
            name="uq_execution_test_step",
        ),
        sa.Index(
            "ix_test_step_results_exec_test_step",
            "execution_record_id",
            "test_id",
            "step_number",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    execution_record_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("test_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_order: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    test_id: Mapped[str] = mapped_column(sa.String(40), nullable=False, index=True)
    test_title: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    page_url: Mapped[str | None] = mapped_column(sa.String(2048), nullable=True)
    execution_readiness: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    test_status: Mapped[str] = mapped_column(sa.String(32), nullable=False, index=True)
    verification_status: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    executed: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    attempted: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    completed: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    test_duration_ms: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    failure_origin: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="none")
    failure_classification: Mapped[str] = mapped_column(
        sa.String(40),
        nullable=False,
        default="none",
        index=True,
    )
    actual_summary: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    expected_summary: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    test_error_details: Mapped[str | None] = mapped_column(sa.String(1500), nullable=True)
    executed_assertions: Mapped[list[str]] = mapped_column(JSONBType, nullable=False, default=list)
    skipped_or_unsupported_assertions: Mapped[list[str]] = mapped_column(
        JSONBType,
        nullable=False,
        default=list,
    )

    step_number: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    instruction: Mapped[str] = mapped_column(sa.String(600), nullable=False)
    action: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    target: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False, index=True)
    expected: Mapped[str | None] = mapped_column(sa.String(600), nullable=True)
    actual: Mapped[str | None] = mapped_column(sa.String(600), nullable=True)
    duration_ms: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    error: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    error_category: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    execution: Mapped[TestExecutionRecord] = relationship(back_populates="step_results")


class EvidenceRecord(Base):
    """Structured evidence and screenshot artifact metadata (paths and metadata only, no binaries)."""

    __tablename__ = "evidence"
    __table_args__ = (
        sa.Index("ix_evidence_type_provenance", "evidence_type", "provenance"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exploration_record_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("explorations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    execution_record_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("test_executions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    test_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True, index=True)
    evidence_type: Mapped[str] = mapped_column(sa.String(64), nullable=False, index=True)
    provenance: Mapped[str] = mapped_column(sa.String(32), nullable=False, default="provider_reported")
    page_url: Mapped[str | None] = mapped_column(sa.String(2048), nullable=True)
    artifact_path: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    metadata_payload: Mapped[dict[str, Any]] = mapped_column(JSONBType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    project: Mapped[Project] = relationship(back_populates="evidence_items")
    exploration: Mapped[ExplorationRecord | None] = relationship(back_populates="evidence_items")
    execution: Mapped[TestExecutionRecord | None] = relationship(back_populates="evidence_items")
