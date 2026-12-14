import { isApiError, type ApiError } from "@/lib/api/errors";
import type {
  RegenerateBlockedTestsRequest,
  RegenerateBlockedTestsResponse,
  RegenerationMode,
  TestCase,
  TestPlanDetail,
} from "@/lib/types/testpilot";

export const MAX_REGENERATION_SELECTION = 12;

export type RegenerationTargeting = "automatic" | "manual";

export type SelectionError = "passed_protected" | "selection_limit";

export interface SelectionUpdate {
  selectedIds: string[];
  error: SelectionError | null;
}

export interface RegenerationError {
  title: string;
  message: string;
  status: number | null;
  category: ApiError["category"] | null;
}

export interface CreateRegenerationRequestOptions {
  targeting: RegenerationTargeting;
  selectedIds?: string[];
  mode: RegenerationMode;
}

export interface RefreshedDetailResult {
  detail: TestPlanDetail;
  refreshed: boolean;
}

export function isAutomaticallyEligible(testCase: TestCase): boolean {
  return (
    testCase.verification_status === "blocked" ||
    testCase.verification_status === "failed" ||
    testCase.execution_readiness === "manual_review_required"
  );
}

export function getDefaultSelectedTestIds(testCases: TestCase[]): string[] {
  return testCases
    .filter(
      (testCase) =>
        testCase.verification_status !== "passed" &&
        isAutomaticallyEligible(testCase),
    )
    .slice(0, MAX_REGENERATION_SELECTION)
    .map((testCase) => testCase.test_id);
}

export function filterSelectableTestIds(
  selectedIds: string[],
  testCases: Pick<TestCase, "test_id" | "verification_status">[],
): string[] {
  const selectableIds = new Set(
    testCases
      .filter((testCase) => testCase.verification_status !== "passed")
      .map((testCase) => testCase.test_id),
  );
  return selectedIds.filter((testId) => selectableIds.has(testId));
}

export function updateSelectedTestIds(
  currentIds: string[],
  testCase: Pick<TestCase, "test_id" | "verification_status">,
  checked: boolean,
): SelectionUpdate {
  if (!checked) {
    return {
      selectedIds: currentIds.filter((testId) => testId !== testCase.test_id),
      error: null,
    };
  }

  if (testCase.verification_status === "passed") {
    return { selectedIds: currentIds, error: "passed_protected" };
  }

  if (currentIds.includes(testCase.test_id)) {
    return { selectedIds: currentIds, error: null };
  }

  if (currentIds.length >= MAX_REGENERATION_SELECTION) {
    return { selectedIds: currentIds, error: "selection_limit" };
  }

  return {
    selectedIds: [...currentIds, testCase.test_id],
    error: null,
  };
}

export function createRegenerationRequest(
  testPlanId: string,
  explorationId: string,
  options: CreateRegenerationRequestOptions,
): RegenerateBlockedTestsRequest {
  if (options.targeting === "automatic") {
    return {
      test_plan_id: testPlanId,
      exploration_id: explorationId,
      mode: options.mode,
      regenerate_passed: false,
    };
  }

  const testIds = [
    ...new Set((options.selectedIds ?? []).map((id) => id.trim()).filter(Boolean)),
  ];
  if (testIds.length === 0) {
    throw new RangeError("At least one test case must be selected.");
  }
  if (testIds.length > MAX_REGENERATION_SELECTION) {
    throw new RangeError(
      `At most ${MAX_REGENERATION_SELECTION} test cases may be selected.`,
    );
  }

  return {
    test_plan_id: testPlanId,
    exploration_id: explorationId,
    test_ids: testIds,
    mode: options.mode,
    regenerate_passed: false,
  };
}

function formatApiError(error: ApiError, mode: RegenerationMode): RegenerationError {
  if (error.status === 404) {
    return {
      title: "Saved data no longer available",
      message:
        "The saved plan, linked exploration, or a selected test case could not be found. Reload the plan and review the selection.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status === 409) {
    return {
      title: "Regeneration conflict",
      message:
        "The plan may have changed, another regeneration may be in progress, or a selected case may be considered passed. Passed tests are protected. Reload the plan and review your selection.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status === 422) {
    return {
      title: "Regeneration request not accepted",
      message:
        "The selected tests or plan details are no longer valid. Reload the plan and select the cases again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status === 503) {
    return {
      title: "Regeneration service unavailable",
      message:
        mode === "gemini_assisted"
          ? "Gemini-assisted regeneration is unavailable because its required model configuration may be missing. Switch to evidence-only mode or contact your administrator."
          : "The regeneration service is unavailable. Try again later or contact your administrator.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status === 429) {
    return {
      title: "Too many regeneration requests",
      message: "The service is rate-limiting requests. Wait a little before trying again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.category === "timeout_error") {
    return {
      title: "Regeneration request timed out",
      message:
        "The server may still be processing this synchronous request. Wait, then reload the saved plan before deciding whether to try again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.category === "network_error") {
    return {
      title: "Backend unavailable",
      message:
        "Could not reach the backend. The request outcome is unknown; reload the saved plan before trying again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status !== null && error.status >= 500) {
    return {
      title: "Regeneration failed",
      message:
        "The backend could not complete this regeneration request. Reload the saved plan before trying again.",
      status: error.status,
      category: error.category,
    };
  }

  return {
    title: "Regeneration failed",
    message:
      "An unexpected error occurred. No updated plan was applied. Reload the saved plan before trying again.",
    status: error.status,
    category: error.category,
  };
}

export type RegenerationLockCategory = "timeout_error" | "network_error";

export function isOutcomeUnknownErrorCategory(
  category: ApiError["category"] | null,
): category is RegenerationLockCategory {
  return category === "timeout_error" || category === "network_error";
}

export function formatRegenerationError(
  error: unknown,
  mode: RegenerationMode,
): RegenerationError {
  if (isApiError(error)) {
    return formatApiError(error, mode);
  }

  return {
    title: "Regeneration failed",
    message:
      "An unexpected error occurred. No updated plan was applied. Reload the saved plan before trying again.",
    status: null,
    category: null,
  };
}

export function mergeRegenerationResponse(
  detail: TestPlanDetail,
  response: RegenerateBlockedTestsResponse,
): TestPlanDetail {
  const nextPlan = response.test_plan;
  return {
    ...detail,
    exploration_id: response.exploration_id ?? detail.exploration_id,
    url: nextPlan.url,
    scope: nextPlan.scope,
    model: nextPlan.model,
    inspection_performed: nextPlan.inspection_performed,
    exploration_status: nextPlan.exploration_status,
    status: nextPlan.status,
    summary: nextPlan.summary,
    test_cases_count: nextPlan.test_cases.length,
    test_plan: nextPlan,
  };
}

export async function fetchRefreshedTestPlanDetail(
  planId: string,
  currentDetail: TestPlanDetail,
  response: RegenerateBlockedTestsResponse | null,
  fetchPlan: (id: string) => Promise<TestPlanDetail>,
): Promise<RefreshedDetailResult> {
  const baseDetail = response
    ? mergeRegenerationResponse(currentDetail, response)
    : currentDetail;
  try {
    const authoritativeDetail = await fetchPlan(planId);
    return { detail: authoritativeDetail, refreshed: true };
  } catch (caught: unknown) {
    if (isApiError(caught) && caught.category === "aborted") {
      throw caught;
    }
    return { detail: baseDetail, refreshed: false };
  }
}
