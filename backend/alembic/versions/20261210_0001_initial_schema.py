"""Initial PostgreSQL schema for projects, explorations, test plans, executions, step results, and evidence.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-10 20:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSON_TYPE = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("base_url", sa.String(length=2048), nullable=False),
        sa.Column("normalized_origin", sa.String(length=512), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_projects_hostname", "projects", ["hostname"], unique=False)
    op.create_index("ix_projects_normalized_origin", "projects", ["normalized_origin"], unique=True)

    op.create_table(
        "explorations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("exploration_id", sa.String(length=64), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("scope", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("inspection_performed", sa.Boolean(), nullable=False),
        sa.Column("authentication_required", sa.Boolean(), nullable=False),
        sa.Column("pages_count", sa.Integer(), nullable=False),
        sa.Column("links_count", sa.Integer(), nullable=False),
        sa.Column("forms_count", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=True),
        sa.Column("steps_taken", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("raw_payload", _JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_explorations_exploration_id", "explorations", ["exploration_id"], unique=True)
    op.create_index("ix_explorations_project_id", "explorations", ["project_id"], unique=False)
    op.create_index("ix_explorations_status", "explorations", ["status"], unique=False)

    op.create_table(
        "test_plans",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("exploration_record_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("exploration_id", sa.String(length=64), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("scope", sa.String(length=500), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("inspection_performed", sa.Boolean(), nullable=False),
        sa.Column("exploration_status", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("test_cases_count", sa.Integer(), nullable=False),
        sa.Column("plan_payload", _JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["exploration_record_id"], ["explorations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_test_plans_exploration_id", "test_plans", ["exploration_id"], unique=False)
    op.create_index(
        "ix_test_plans_exploration_record_id",
        "test_plans",
        ["exploration_record_id"],
        unique=True,
    )
    op.create_index("ix_test_plans_project_id", "test_plans", ["project_id"], unique=False)

    op.create_table(
        "test_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("exploration_record_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("test_plan_record_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("exploration_id", sa.String(length=64), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("requested_test_ids", _JSON_TYPE, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_requested", sa.Integer(), nullable=False),
        sa.Column("attempted_count", sa.Integer(), nullable=False),
        sa.Column("completed_count", sa.Integer(), nullable=False),
        sa.Column("executed_count", sa.Integer(), nullable=False),
        sa.Column("passed_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("assertion_failure_count", sa.Integer(), nullable=False),
        sa.Column("blocked_count", sa.Integer(), nullable=False),
        sa.Column("automation_error_count", sa.Integer(), nullable=False),
        sa.Column("executed_assertions_count", sa.Integer(), nullable=False),
        sa.Column("skipped_or_unsupported_assertions_count", sa.Integer(), nullable=False),
        sa.Column("event_loop_class", sa.String(length=120), nullable=True),
        sa.Column("total_duration_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["exploration_record_id"], ["explorations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["test_plan_record_id"], ["test_plans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_test_executions_execution_id", "test_executions", ["execution_id"], unique=True)
    op.create_index("ix_test_executions_exploration_id", "test_executions", ["exploration_id"], unique=False)
    op.create_index(
        "ix_test_executions_exploration_record_id",
        "test_executions",
        ["exploration_record_id"],
        unique=False,
    )
    op.create_index("ix_test_executions_project_id", "test_executions", ["project_id"], unique=False)
    op.create_index("ix_test_executions_status", "test_executions", ["status"], unique=False)
    op.create_index(
        "ix_test_executions_test_plan_record_id",
        "test_executions",
        ["test_plan_record_id"],
        unique=False,
    )

    op.create_table(
        "test_step_results",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("execution_record_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("case_order", sa.Integer(), nullable=False),
        sa.Column("test_id", sa.String(length=40), nullable=False),
        sa.Column("test_title", sa.String(length=160), nullable=False),
        sa.Column("page_url", sa.String(length=2048), nullable=True),
        sa.Column("execution_readiness", sa.String(length=40), nullable=False),
        sa.Column("test_status", sa.String(length=32), nullable=False),
        sa.Column("verification_status", sa.String(length=32), nullable=False),
        sa.Column("executed", sa.Boolean(), nullable=False),
        sa.Column("attempted", sa.Boolean(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("test_duration_ms", sa.Float(), nullable=False),
        sa.Column("failure_origin", sa.String(length=40), nullable=False),
        sa.Column("failure_classification", sa.String(length=40), nullable=False),
        sa.Column("actual_summary", sa.String(length=1000), nullable=True),
        sa.Column("expected_summary", sa.String(length=1000), nullable=True),
        sa.Column("screenshot_path", sa.String(length=500), nullable=True),
        sa.Column("test_error_details", sa.String(length=1500), nullable=True),
        sa.Column("executed_assertions", _JSON_TYPE, nullable=False),
        sa.Column("skipped_or_unsupported_assertions", _JSON_TYPE, nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("instruction", sa.String(length=600), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("target", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("expected", sa.String(length=600), nullable=True),
        sa.Column("actual", sa.String(length=600), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("error", sa.String(length=1000), nullable=True),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["execution_record_id"], ["test_executions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "execution_record_id",
            "test_id",
            "step_number",
            name="uq_execution_test_step",
        ),
    )
    op.create_index(
        "ix_test_step_results_exec_test_step",
        "test_step_results",
        ["execution_record_id", "test_id", "step_number"],
        unique=False,
    )
    op.create_index(
        "ix_test_step_results_execution_record_id",
        "test_step_results",
        ["execution_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_test_step_results_failure_classification",
        "test_step_results",
        ["failure_classification"],
        unique=False,
    )
    op.create_index("ix_test_step_results_status", "test_step_results", ["status"], unique=False)
    op.create_index("ix_test_step_results_test_id", "test_step_results", ["test_id"], unique=False)
    op.create_index(
        "ix_test_step_results_test_status",
        "test_step_results",
        ["test_status"],
        unique=False,
    )

    op.create_table(
        "evidence",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("exploration_record_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_record_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("test_id", sa.String(length=40), nullable=True),
        sa.Column("evidence_type", sa.String(length=64), nullable=False),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("page_url", sa.String(length=2048), nullable=True),
        sa.Column("artifact_path", sa.String(length=500), nullable=True),
        sa.Column("mime_type", sa.String(length=120), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), nullable=True),
        sa.Column("metadata_payload", _JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["execution_record_id"], ["test_executions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["exploration_record_id"], ["explorations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evidence_evidence_type", "evidence", ["evidence_type"], unique=False)
    op.create_index(
        "ix_evidence_execution_record_id",
        "evidence",
        ["execution_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_exploration_record_id",
        "evidence",
        ["exploration_record_id"],
        unique=False,
    )
    op.create_index("ix_evidence_project_id", "evidence", ["project_id"], unique=False)
    op.create_index("ix_evidence_test_id", "evidence", ["test_id"], unique=False)
    op.create_index(
        "ix_evidence_type_provenance",
        "evidence",
        ["evidence_type", "provenance"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_evidence_type_provenance", table_name="evidence")
    op.drop_index("ix_evidence_test_id", table_name="evidence")
    op.drop_index("ix_evidence_project_id", table_name="evidence")
    op.drop_index("ix_evidence_exploration_record_id", table_name="evidence")
    op.drop_index("ix_evidence_execution_record_id", table_name="evidence")
    op.drop_index("ix_evidence_evidence_type", table_name="evidence")
    op.drop_table("evidence")

    op.drop_index("ix_test_step_results_test_status", table_name="test_step_results")
    op.drop_index("ix_test_step_results_test_id", table_name="test_step_results")
    op.drop_index("ix_test_step_results_status", table_name="test_step_results")
    op.drop_index("ix_test_step_results_failure_classification", table_name="test_step_results")
    op.drop_index("ix_test_step_results_execution_record_id", table_name="test_step_results")
    op.drop_index("ix_test_step_results_exec_test_step", table_name="test_step_results")
    op.drop_table("test_step_results")

    op.drop_index("ix_test_executions_test_plan_record_id", table_name="test_executions")
    op.drop_index("ix_test_executions_status", table_name="test_executions")
    op.drop_index("ix_test_executions_project_id", table_name="test_executions")
    op.drop_index("ix_test_executions_exploration_record_id", table_name="test_executions")
    op.drop_index("ix_test_executions_exploration_id", table_name="test_executions")
    op.drop_index("ix_test_executions_execution_id", table_name="test_executions")
    op.drop_table("test_executions")

    op.drop_index("ix_test_plans_project_id", table_name="test_plans")
    op.drop_index("ix_test_plans_exploration_record_id", table_name="test_plans")
    op.drop_index("ix_test_plans_exploration_id", table_name="test_plans")
    op.drop_table("test_plans")

    op.drop_index("ix_explorations_status", table_name="explorations")
    op.drop_index("ix_explorations_project_id", table_name="explorations")
    op.drop_index("ix_explorations_exploration_id", table_name="explorations")
    op.drop_table("explorations")

    op.drop_index("ix_projects_normalized_origin", table_name="projects")
    op.drop_index("ix_projects_hostname", table_name="projects")
    op.drop_table("projects")
