"""Pydantic schemas for TestPilot AI."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.exploration import (
    AccessibleNameSource,
    ButtonInfo,
    CheckboxInfo,
    EvidenceProvenance,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    HeadingLevel,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.persistence import (
    DashboardExecutionRunCounts,
    DashboardSummaryResponse,
    DashboardTestCaseOutcomeCounts,
    EvidenceMetadataItem,
    ExecutionDetail,
    ExecutionHistoryItem,
    ExplorationDetail,
    ExplorationSummaryItem,
    PaginatedExecutionsResponse,
    PaginatedExplorationsResponse,
    PaginatedProjectsResponse,
    PaginatedTestPlansResponse,
    ProjectDetail,
    ProjectSummary,
    TestPlanDetail,
    TestPlanSummaryItem,
)
from app.schemas.test import (
    ExecutionReadiness,
    ExecutionStatus,
    ExecutionSummary,
    FailureClassification,
    FailureOrigin,
    GenerateFromExplorationRequest,
    RegenerateBlockedTestsRequest,
    RegenerateBlockedTestsResponse,
    RegenerationMode,
    StepErrorCategory,
    StepStatus,
    TestCase,
    TestCategory,
    TestExecutionRequest,
    TestExecutionResult,
    TestPlan,
    TestPriority,
    TestStepResult,
    VerificationStatus,
    WebsiteRequest,
    validate_public_http_url,
    verify_public_dns_resolution,
)


class InspectAndGenerateResponse(BaseModel):
    """Combined response for TinyFish exploration followed by Gemini test generation."""

    success: bool = Field(
        ...,
        description="True when both TinyFish exploration and Gemini test generation succeeded.",
    )
    exploration_id: str | None = Field(
        default=None,
        description="Unique persisted identifier of the saved exploration, when exploration succeeded.",
    )
    test_plan_id: str | None = Field(
        default=None,
        description="UUID of the saved database test plan record when database persistence is enabled.",
    )
    exploration: WebsiteExploration | None = Field(
        default=None,
        description="Factual website structure discovered by TinyFish in read-only mode.",
    )
    test_plan: TestPlan | None = Field(
        default=None,
        description="Website-specific proposed test scenarios grounded in exploration data.",
    )
    error: str | None = Field(
        default=None,
        description="Error message when a downstream stage fails after exploration succeeded.",
    )


__all__ = [
    "AccessibleNameSource",
    "ButtonInfo",
    "CheckboxInfo",
    "DashboardExecutionRunCounts",
    "DashboardSummaryResponse",
    "DashboardTestCaseOutcomeCounts",
    "EvidenceMetadataItem",
    "EvidenceProvenance",
    "ExecutionDetail",
    "ExecutionHistoryItem",
    "ExecutionReadiness",
    "ExecutionStatus",
    "ExecutionSummary",
    "ExplorationDetail",
    "ExplorationSummaryItem",
    "FailureClassification",
    "FailureOrigin",
    "FieldInfo",
    "FormInfo",
    "GenerateFromExplorationRequest",
    "HeadingInfo",
    "HeadingLevel",
    "InspectAndGenerateResponse",
    "LinkInfo",
    "PageInfo",
    "PaginatedExecutionsResponse",
    "PaginatedExplorationsResponse",
    "PaginatedProjectsResponse",
    "PaginatedTestPlansResponse",
    "ProjectDetail",
    "ProjectSummary",
    "RegenerateBlockedTestsRequest",
    "RegenerateBlockedTestsResponse",
    "RegenerationMode",
    "StepErrorCategory",
    "StepStatus",
    "TestCase",
    "TestCategory",
    "TestExecutionRequest",
    "TestExecutionResult",
    "TestPlan",
    "TestPlanDetail",
    "TestPlanSummaryItem",
    "TestPriority",
    "TestStepResult",
    "VerificationStatus",
    "WebsiteExploration",
    "WebsiteRequest",
    "validate_public_http_url",
    "verify_public_dns_resolution",
]
