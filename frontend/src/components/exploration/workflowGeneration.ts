import { ApiError, isApiError, type ApiErrorCategory } from "@/lib/api/errors";
import type {
  InspectAndGenerateResponse,
  TestCase,
  TestPlan,
  WebsiteExploration,
} from "@/lib/types/testpilot";
import { MAX_SCOPE_LENGTH, MAX_URL_LENGTH } from "@/lib/validation/url";

export type WorkflowMode = "combined" | "explore_only" | "url_only";

export const DEFAULT_WORKFLOW_MODE: WorkflowMode = "combined";
export const MAX_SELECTED_TESTS = 12;

export interface WorkflowModeOption {
  value: WorkflowMode;
  label: string;
  shortLabel: string;
  badgeLabel: string;
  description: string;
  submitLabel: string;
  submittingLabel: string;
  cancelLabel: string;
  timeoutNotice: string;
  footerHint: string;
}

export const WORKFLOW_MODE_OPTIONS: readonly WorkflowModeOption[] = [
  {
    value: "combined",
    label: "Explore & Generate (Recommended)",
    shortLabel: "Explore & Generate",
    badgeLabel: "Grounded",
    description:
      "Runs read-only TinyFish exploration, Playwright DOM checks, and Gemini test generation in one workflow.",
    submitLabel: "Explore & Generate Tests",
    submittingLabel: "Exploring & Generating...",
    cancelLabel: "Cancel Workflow",
    timeoutNotice:
      "The combined exploration and generation request can take up to 300 seconds. Backend work may continue if cancelled.",
    footerHint: "Read-only mode: inspects public pages and grounds executable tests.",
  },
  {
    value: "explore_only",
    label: "Explore Only (Step-by-Step)",
    shortLabel: "Explore Only",
    badgeLabel: "Step-by-Step",
    description:
      "Inspects the site with TinyFish and DOM checks first so you can review evidence before generating test cases.",
    submitLabel: "Start Exploration",
    submittingLabel: "Running Exploration...",
    cancelLabel: "Cancel Exploration",
    timeoutNotice:
      "The browser exploration request can take up to 300 seconds. The backend operation may continue if the request is cancelled.",
    footerHint: "Read-only mode: forms are never submitted.",
  },
  {
    value: "url_only",
    label: "URL-Only Quick Plan",
    shortLabel: "URL-Only",
    badgeLabel: "Proposed Only",
    description:
      "Generates proposed test hypotheses from the target URL and scope without crawling or inspecting the live website.",
    submitLabel: "Generate Proposed Plan",
    submittingLabel: "Generating Proposed Plan...",
    cancelLabel: "Cancel Generation",
    timeoutNotice:
      "URL-only generation uses a 90-second request timeout. Cancelling stops waiting in this browser.",
    footerHint:
      "Fast draft mode: scenarios remain proposed_only until website exploration runs.",
  },
] as const;

export interface WorkflowError {
  title: string;
  message: string;
  details: string[];
  status: number | null;
  category: ApiErrorCategory | null;
}

export type CombinedResponseOutcome =
  | {
      kind: "complete";
      explorationId: string;
      exploration: WebsiteExploration;
      testPlan: TestPlan;
    }
  | {
      kind: "partial_exploration_saved";
      explorationId: string | null;
      exploration: WebsiteExploration;
      title: string;
      message: string;
    }
  | {
      kind: "invalid_response";
      title: string;
      message: string;
    };

export type PlanExecutionMode =
  | "ready"
  | "url_only_proposed"
  | "missing_exploration_id"
  | "no_eligible_tests";

export interface TestPlanExecutionCapability {
  mode: PlanExecutionMode;
  canExecute: boolean;
  resolvedExplorationId: string | null;
  eligibleCount: number;
  showUpgradeAction: boolean;
  title: string;
  description: string;
}

export function getWorkflowModeOption(mode: WorkflowMode): WorkflowModeOption {
  const match = WORKFLOW_MODE_OPTIONS.find((option) => option.value === mode);
  return match ?? WORKFLOW_MODE_OPTIONS[0];
}

export function parseWorkflowMode(value: string | null | undefined): WorkflowMode {
  const normalized = value?.trim().toLowerCase();
  if (
    normalized === "combined" ||
    normalized === "explore_only" ||
    normalized === "url_only"
  ) {
    return normalized;
  }
  return DEFAULT_WORKFLOW_MODE;
}

export function isAbortError(error: unknown): boolean {
  return (
    (isApiError(error) && error.category === "aborted") ||
    (typeof error === "object" &&
      error !== null &&
      "name" in error &&
      error.name === "AbortError")
  );
}

export function getSafeWebsiteValidationDetails(error: ApiError): string[] {
  const details = error.validationErrors.slice(0, 5).map((item) => {
    const field = item.loc.find(
      (segment) => segment === "url" || segment === "scope",
    );

    if (field === "url") {
      if (item.type === "missing") {
        return "Target Website URL is required.";
      }
      if (item.type === "string_too_long") {
        return `Target Website URL must not exceed ${MAX_URL_LENGTH} characters.`;
      }
      if (item.type === "url_parsing" || item.type === "value_error") {
        return "Target Website URL must be a valid public HTTP or HTTPS URL.";
      }
      return "Target Website URL was rejected. Check the URL and try again.";
    }

    if (field === "scope") {
      if (item.type === "string_too_long") {
        return `Testing scope must not exceed ${MAX_SCOPE_LENGTH} characters.`;
      }
      if (item.type === "string_too_short" || item.type === "value_error") {
        return "Testing scope must contain at least 2 non-whitespace characters.";
      }
      return "Testing scope was rejected. Check the scope and try again.";
    }

    return "The URL or testing scope was rejected. Check the values and try again.";
  });

  return [...new Set(details)];
}

export function formatUrlOnlyGenerationError(error: unknown): WorkflowError {
  if (isApiError(error)) {
    if (error.category === "validation_error" || error.status === 422) {
      return {
        title: "Request validation failed",
        message:
          "The URL or testing scope was not accepted. Check the requirements and try again.",
        details: getSafeWebsiteValidationDetails(error),
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error" || error.status === 504) {
      return {
        title: "URL-only generation timed out",
        message:
          "Gemini took too long to generate the proposed plan. Wait briefly before retrying.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "network_error") {
      return {
        title: "Unable to reach backend API",
        message:
          "Could not reach the backend. Check your connection and try again.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "aborted") {
      return {
        title: "Generation request was cancelled",
        message: "The URL-only generation request was cancelled in this browser.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "parse_error") {
      return {
        title: "Unexpected backend response format",
        message:
          "The backend returned an unexpected response while generating the test plan. Try again later.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (
      error.category === "lock_timeout" ||
      error.category === "write_failure" ||
      error.category === "database_error" ||
      error.category === "persistence_error"
    ) {
      return {
        title: "Test plan could not be saved",
        message:
          "The generated test plan could not be saved due to a persistence issue. Try again later.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 429) {
      return {
        title: "Generation rate limited",
        message: "Too many requests to the generation service. Wait briefly and try again.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 502 || error.status === 503) {
      return {
        title: "Generation service unavailable",
        message:
          "The AI test generation service is temporarily unavailable or returned an invalid plan. Try again later.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "URL-only test generation failed",
      message:
        error.status !== null && error.status >= 500
          ? "The backend could not complete test generation. Try again later."
          : "The URL-only generation request failed. Check the URL and testing scope.",
      details: [],
      status: error.status,
      category: error.category,
    };
  }

  if (isAbortError(error)) {
    return {
      title: "Generation request was cancelled",
      message: "The URL-only generation request was cancelled in this browser.",
      details: [],
      status: null,
      category: "aborted",
    };
  }

  return {
    title: "Unexpected error",
    message:
      "An unexpected error occurred during URL-only test generation. Please try again.",
    details: [],
    status: null,
    category: null,
  };
}

export function formatCombinedWorkflowError(error: unknown): WorkflowError {
  if (isApiError(error)) {
    if (error.category === "validation_error" || error.status === 422) {
      return {
        title: "Request validation failed",
        message:
          "The URL or testing scope was not accepted. Check the requirements and try again.",
        details: getSafeWebsiteValidationDetails(error),
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 409) {
      return {
        title: "Duplicate exploration in progress",
        message:
          "An exploration for this URL and scope is already running. Wait for it to finish before retrying.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error" || error.status === 504) {
      return {
        title: "Combined workflow timed out",
        message:
          "The combined exploration and generation request timed out. The backend may still finish and save the exploration; check Saved Explorations before retrying.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "network_error") {
      return {
        title: "Unable to reach backend API",
        message:
          "Could not reach the backend. Check your connection and Saved Explorations before retrying.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "aborted") {
      return {
        title: "Workflow request was cancelled",
        message:
          "Request cancelled in this browser. The backend operation may continue running.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "parse_error") {
      return {
        title: "Unexpected backend response format",
        message:
          "The backend returned an unexpected response during the combined workflow. Check Saved Explorations or try again.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (
      error.category === "lock_timeout" ||
      error.category === "write_failure" ||
      error.category === "database_error" ||
      error.category === "persistence_error"
    ) {
      return {
        title: "Workflow results could not be saved",
        message:
          "The combined workflow could not save its results due to a persistence issue. Try again later.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 429) {
      return {
        title: "Service rate limited",
        message: "Too many requests. Wait briefly and try again.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 502 || error.status === 503) {
      return {
        title: "Exploration or generation service unavailable",
        message:
          "The website exploration or AI generation service is temporarily unavailable. Try again later.",
        details: [],
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "Combined workflow failed",
      message:
        error.status !== null && error.status >= 500
          ? "The backend could not complete exploration and generation. Try again later."
          : "The request failed. Check the URL and testing scope.",
      details: [],
      status: error.status,
      category: error.category,
    };
  }

  if (isAbortError(error)) {
    return {
      title: "Workflow request was cancelled",
      message:
        "Request cancelled in this browser. The backend operation may continue running.",
      details: [],
      status: null,
      category: "aborted",
    };
  }

  return {
    title: "Unexpected error",
    message:
      "An unexpected error occurred while exploring the site and generating tests. Please try again.",
    details: [],
    status: null,
    category: null,
  };
}

export function deriveCombinedResponseOutcome(
  response: InspectAndGenerateResponse | null | undefined,
): CombinedResponseOutcome {
  if (!response) {
    return {
      kind: "invalid_response",
      title: "Combined workflow response unavailable",
      message:
        "The backend did not return a workflow response. Check Saved Explorations before retrying.",
    };
  }

  if (response.success === true) {
    if (!response.exploration || !response.test_plan) {
      return {
        kind: "invalid_response",
        title: "Incomplete workflow response",
        message:
          "The backend reported success but omitted exploration or test-plan data. Check Saved Explorations before retrying.",
      };
    }

    const resolvedId =
      response.exploration_id?.trim() ||
      response.exploration.exploration_id?.trim() ||
      "";
    if (!resolvedId) {
      return {
        kind: "invalid_response",
        title: "Incomplete workflow response",
        message:
          "The backend succeeded without an exploration identifier. Refresh Saved Explorations or retry.",
      };
    }

    return {
      kind: "complete",
      explorationId: resolvedId,
      exploration: response.exploration,
      testPlan: response.test_plan,
    };
  }

  if (response.exploration) {
    const resolvedId =
      response.exploration_id?.trim() ||
      response.exploration.exploration_id?.trim() ||
      null;

    return {
      kind: "partial_exploration_saved",
      explorationId: resolvedId,
      exploration: response.exploration,
      title: "Exploration succeeded, but test generation failed",
      message: resolvedId
        ? `Website exploration was saved as ${resolvedId}. You can inspect the discovered evidence and retry test generation below without re-running TinyFish.`
        : "Website exploration completed, but test generation could not be completed. Review the exploration evidence below before retrying.",
    };
  }

  return {
    kind: "invalid_response",
    title: "Combined workflow did not complete",
    message:
      "Neither website exploration nor test generation returned usable data. Please try again.",
  };
}

export function isExecutableTestCase(testCase: TestCase): boolean {
  return (
    testCase.execution_readiness === "deterministic_executable" &&
    testCase.manual_review_required === false
  );
}

export function filterEligibleTestIds(
  selectedIds: readonly string[],
  testCases: readonly TestCase[],
  maxSelected = MAX_SELECTED_TESTS,
): string[] {
  const limit = Number.isInteger(maxSelected) && maxSelected >= 0 ? maxSelected : MAX_SELECTED_TESTS;
  const eligibleIds = new Set(
    testCases.filter(isExecutableTestCase).map((testCase) => testCase.test_id),
  );
  const result: string[] = [];

  for (const rawId of selectedIds) {
    const id = rawId.trim();
    if (!id || !eligibleIds.has(id) || result.includes(id)) {
      continue;
    }
    result.push(id);
    if (result.length >= limit) {
      break;
    }
  }

  return result;
}

export function getTestPlanExecutionCapability(
  testPlan: TestPlan | null | undefined,
  fallbackExplorationId?: string | null,
): TestPlanExecutionCapability {
  if (!testPlan) {
    return {
      mode: "url_only_proposed",
      canExecute: false,
      resolvedExplorationId: null,
      eligibleCount: 0,
      showUpgradeAction: false,
      title: "Test plan unavailable",
      description: "Generate or load a test plan before selecting tests to execute.",
    };
  }

  const resolvedExplorationId =
    testPlan.exploration_id?.trim() ||
    fallbackExplorationId?.trim() ||
    null;
  const testCases = Array.isArray(testPlan.test_cases) ? testPlan.test_cases : [];
  const eligibleCount = testCases.filter(isExecutableTestCase).length;

  if (!testPlan.inspection_performed) {
    return {
      mode: "url_only_proposed",
      canExecute: false,
      resolvedExplorationId: null,
      eligibleCount: 0,
      showUpgradeAction: true,
      title: "Website exploration is required for Playwright execution",
      description:
        "URL-only scenarios are proposed hypotheses generated without live DOM inspection, so every case stays proposed_only without verified selectors. Explore the website to generate deterministic executable tests.",
    };
  }

  if (!resolvedExplorationId) {
    return {
      mode: "missing_exploration_id",
      canExecute: false,
      resolvedExplorationId: null,
      eligibleCount,
      showUpgradeAction: true,
      title: "Saved exploration unavailable for execution",
      description:
        "This test plan does not have a saved exploration ID, so deterministic Playwright execution cannot be started.",
    };
  }

  if (eligibleCount === 0) {
    return {
      mode: "no_eligible_tests",
      canExecute: false,
      resolvedExplorationId,
      eligibleCount: 0,
      showUpgradeAction: false,
      title: "No eligible deterministic tests",
      description:
        "None of the scenarios in this plan are deterministic executable without manual-review requirements.",
    };
  }

  return {
    mode: "ready",
    canExecute: true,
    resolvedExplorationId,
    eligibleCount,
    showUpgradeAction: false,
    title: "Ready for deterministic execution",
    description:
      "Select eligible deterministic tests below to run read-only Playwright checks against the inspected site.",
  };
}
