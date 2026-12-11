"""Service layer for TestPilot AI."""

from app.services.exploration_store import (
    ExplorationNotFoundError,
    ExplorationStore,
    ExplorationStoreError,
    IncompleteExplorationError,
    InvalidExplorationIdError,
    StoredExplorationRecord,
    validate_completed_exploration,
    validate_exploration_id,
)
from app.services.gemini import (
    GeminiConfigurationError,
    GeminiServiceError,
    generate_test_plan,
    generate_test_plan_from_exploration,
)
from app.services.playwright_executor import execute_test_cases
from app.services.test_plan_store import (
    MalformedTestPlanError,
    StoredTestPlanRecord,
    TestPlanNotFoundError,
    TestPlanStore,
    TestPlanStoreError,
)
from app.services.tinyfish import (
    TinyFishConfigurationError,
    TinyFishServiceError,
    explore_website,
)

__all__ = [
    "ExplorationNotFoundError",
    "ExplorationStore",
    "ExplorationStoreError",
    "GeminiConfigurationError",
    "GeminiServiceError",
    "IncompleteExplorationError",
    "InvalidExplorationIdError",
    "MalformedTestPlanError",
    "StoredExplorationRecord",
    "StoredTestPlanRecord",
    "TestPlanNotFoundError",
    "TestPlanStore",
    "TestPlanStoreError",
    "TinyFishConfigurationError",
    "TinyFishServiceError",
    "execute_test_cases",
    "explore_website",
    "generate_test_plan",
    "generate_test_plan_from_exploration",
    "validate_completed_exploration",
    "validate_exploration_id",
]
