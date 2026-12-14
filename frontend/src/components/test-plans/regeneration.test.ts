import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import type {
  RegenerateBlockedTestsResponse,
  TestCase,
  TestPlan,
  TestPlanDetail,
} from "@/lib/types/testpilot";

const FRONTEND_SRC_DIR = path.resolve(process.cwd(), "src");

type ResolveResult = { url: string; shortCircuit?: boolean };
type NextResolve = (specifier: string, context: unknown) => ResolveResult;
type RegisterHooksFn = (hooks: {
  resolve: (specifier: string, context: unknown, nextResolve: NextResolve) => ResolveResult;
}) => void;

const registerHooks = (nodeModule as unknown as { registerHooks?: RegisterHooksFn })
  .registerHooks;
if (typeof registerHooks === "function") {
  registerHooks({
    resolve(specifier: string, context: unknown, nextResolve: NextResolve): ResolveResult {
      if (specifier.startsWith("@/")) {
        const candidate = path.join(FRONTEND_SRC_DIR, `${specifier.slice(2)}.ts`);
        return nextResolve(pathToFileURL(candidate).href, context);
      }
      return nextResolve(specifier, context);
    },
  });
}

const {
  createRegenerationRequest,
  fetchRefreshedTestPlanDetail,
  filterSelectableTestIds,
  formatRegenerationError,
  getDefaultSelectedTestIds,
  isOutcomeUnknownErrorCategory,
  mergeRegenerationResponse,
  updateSelectedTestIds,
  MAX_REGENERATION_SELECTION,
} = await import("@/components/test-plans/regeneration");
const { ApiError } = await import("@/lib/api/errors");

function makeTestCase(
  testId: string,
  overrides: Partial<{
    verification_status: "proposed" | "passed" | "failed" | "blocked";
    execution_readiness:
      | "proposed_only"
      | "deterministic_executable"
      | "manual_setup_required"
      | "manual_review_required";
  }> = {},
): TestCase {
  return {
    test_id: testId,
    name: testId,
    title: `Test ${testId}`,
    description: "",
    page_url: null,
    category: "functional" as const,
    priority: "medium" as const,
    preconditions: [],
    steps: [],
    expected_result: "",
    locator_hints: [],
    execution_readiness: overrides.execution_readiness ?? "proposed_only",
    manual_review_required: false,
    manual_review_reason: null,
    verification_status: overrides.verification_status ?? "proposed",
    referenced_elements: [],
    verification_instructions: null,
    assumptions: [],
  };
}

test("preselects automatically eligible non-passed cases and caps selection at 12", () => {
  const cases = Array.from({ length: 14 }, (_, index) =>
    makeTestCase(`blocked-${index}`, { verification_status: "blocked" }),
  );
  cases.push(makeTestCase("passed", { verification_status: "passed" }));

  const selectedIds = getDefaultSelectedTestIds(cases);

  assert.equal(selectedIds.length, MAX_REGENERATION_SELECTION);
  assert.equal(selectedIds.includes("passed"), false);
  assert.deepEqual(selectedIds, cases.slice(0, 12).map((testCase) => testCase.test_id));
});

test("preselects manual-review-required cases even when verification is proposed", () => {
  assert.deepEqual(
    getDefaultSelectedTestIds([
      makeTestCase("manual", { execution_readiness: "manual_review_required" }),
    ]),
    ["manual"],
  );
});

test("passed cases cannot be added to a regeneration selection", () => {
  const currentIds = ["blocked-1"];
  const result = updateSelectedTestIds(
    currentIds,
    makeTestCase("passed-1", { verification_status: "passed" }),
    true,
  );

  assert.deepEqual(result, {
    selectedIds: currentIds,
    error: "passed_protected",
  });
});

test("selection cannot exceed 12 and can remove a selected case", () => {
  const currentIds = Array.from(
    { length: MAX_REGENERATION_SELECTION },
    (_, index) => `test-${index}`,
  );
  const limited = updateSelectedTestIds(
    currentIds,
    makeTestCase("test-extra"),
    true,
  );
  assert.equal(limited.error, "selection_limit");
  assert.deepEqual(limited.selectedIds, currentIds);

  const removed = updateSelectedTestIds(
    currentIds,
    makeTestCase("test-0"),
    false,
  );
  assert.equal(removed.error, null);
  assert.deepEqual(removed.selectedIds, currentIds.slice(1));
});

test("manual request includes explicit IDs, selected mode, exploration, and passed protection", () => {
  assert.deepEqual(
    createRegenerationRequest("plan-uuid", "exploration-1", {
      targeting: "manual",
      selectedIds: [" case-a ", "case-b", "case-a"],
      mode: "gemini_assisted",
    }),
    {
      test_plan_id: "plan-uuid",
      exploration_id: "exploration-1",
      test_ids: ["case-a", "case-b"],
      mode: "gemini_assisted",
      regenerate_passed: false,
    },
  );
});

test("automatic targeting omits test_ids so backend targets blocked, failed, error, and manual-review cases", () => {
  const request = createRegenerationRequest("plan-uuid", "exploration-1", {
    targeting: "automatic",
    selectedIds: ["ignored-manual-id"],
    mode: "evidence_only",
  });

  assert.equal("test_ids" in request, false);
  assert.deepEqual(request, {
    test_plan_id: "plan-uuid",
    exploration_id: "exploration-1",
    mode: "evidence_only",
    regenerate_passed: false,
  });
});

test("manual request builder rejects empty and over-limit selections", () => {
  assert.throws(
    () =>
      createRegenerationRequest("plan", "exploration", {
        targeting: "manual",
        selectedIds: [],
        mode: "evidence_only",
      }),
    RangeError,
  );
  assert.throws(
    () =>
      createRegenerationRequest("plan", "exploration", {
        targeting: "manual",
        selectedIds: Array.from(
          { length: MAX_REGENERATION_SELECTION + 1 },
          (_, i) => `test-${i}`,
        ),
        mode: "evidence_only",
      }),
    RangeError,
  );
});

test("filterSelectableTestIds removes passed or missing test cases after plan updates", () => {
  const updatedCases = [
    makeTestCase("TC-001", { verification_status: "passed" }),
    makeTestCase("TC-002", { verification_status: "blocked" }),
    makeTestCase("TC-003", { verification_status: "proposed" }),
  ];

  assert.deepEqual(
    filterSelectableTestIds(["TC-001", "TC-002", "TC-003", "TC-999"], updatedCases),
    ["TC-002", "TC-003"],
  );
});

test("error formatting maps statuses safely and explains timeout uncertainty", () => {
  const conflict = formatRegenerationError(
    new ApiError({
      message: "database stack details",
      status: 409,
      category: "http_error",
      endpoint: "/api/tests/regenerate-blocked",
    }),
    "evidence_only",
  );
  assert.match(conflict.message, /Passed tests are protected/);
  assert.doesNotMatch(conflict.message, /database stack details/);

  const timeout = formatRegenerationError(
    new ApiError({
      message: "raw timeout detail",
      status: null,
      category: "timeout_error",
      endpoint: "/api/tests/regenerate-blocked",
    }),
    "gemini_assisted",
  );
  assert.match(timeout.message, /server may still be processing/);
  assert.doesNotMatch(timeout.message, /raw timeout detail/);

  const unavailable = formatRegenerationError(
    new ApiError({
      message: "raw configuration detail",
      status: 503,
      category: "http_error",
      endpoint: "/api/tests/regenerate-blocked",
    }),
    "gemini_assisted",
  );
  assert.match(unavailable.message, /Gemini-assisted regeneration is unavailable/);
  assert.doesNotMatch(unavailable.message, /raw configuration detail/);

  const mappedErrors = [
    {
      status: 404,
      category: "http_error" as const,
      expected: /could not be found/,
    },
    {
      status: 422,
      category: "validation_error" as const,
      expected: /no longer valid/,
    },
    {
      status: 429,
      category: "http_error" as const,
      expected: /rate-limiting/,
    },
    {
      status: 500,
      category: "http_error" as const,
      expected: /could not complete/,
    },
  ];
  for (const mapped of mappedErrors) {
    const formatted = formatRegenerationError(
      new ApiError({
        message: "private backend detail",
        status: mapped.status,
        category: mapped.category,
        endpoint: "/api/tests/regenerate-blocked",
      }),
      "evidence_only",
    );
    assert.match(formatted.message, mapped.expected);
    assert.doesNotMatch(formatted.message, /private backend detail/);
  }

  const network = formatRegenerationError(
    new ApiError({
      message: "private network detail",
      status: null,
      category: "network_error",
      endpoint: "/api/tests/regenerate-blocked",
    }),
    "evidence_only",
  );
  assert.match(network.message, /outcome is unknown/);
  assert.doesNotMatch(network.message, /private network detail/);

  assert.equal(isOutcomeUnknownErrorCategory(timeout.category), true);
  assert.equal(isOutcomeUnknownErrorCategory(network.category), true);
  assert.equal(isOutcomeUnknownErrorCategory(conflict.category), false);
  assert.equal(isOutcomeUnknownErrorCategory(unavailable.category), false);
  assert.equal(isOutcomeUnknownErrorCategory("validation_error"), false);
  assert.equal(isOutcomeUnknownErrorCategory("parse_error"), false);
  assert.equal(isOutcomeUnknownErrorCategory("aborted"), false);
  assert.equal(isOutcomeUnknownErrorCategory(null), false);
});

test("successful response merges plan fields without fabricating timestamps and refreshes via getTestPlan", async () => {
  const testPlan = (testCases: TestCase[], summary = "Summary"): TestPlan => ({
    exploration_id: "exploration-1",
    url: "https://example.com",
    scope: "",
    model: "test-model",
    inspection_performed: false,
    exploration_status: null,
    status: "proposed",
    disclaimer: "",
    summary,
    test_cases: testCases,
  });
  const currentPlan: TestPlanDetail = {
    id: "plan-1",
    project_id: "project-1",
    exploration_record_id: null,
    exploration_id: "exploration-1",
    url: "https://example.com",
    scope: "",
    model: "test-model",
    inspection_performed: false,
    exploration_status: null,
    status: "proposed",
    summary: "Old summary",
    test_cases_count: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    test_plan: testPlan([makeTestCase("old")], "Old summary"),
  };
  const updatedPlanPayload = testPlan(
    [makeTestCase("updated-1"), makeTestCase("updated-2")],
    "Updated summary",
  );
  const response: RegenerateBlockedTestsResponse = {
    test_plan_id: "plan-1",
    exploration_id: "exploration-1",
    mode: "evidence_only",
    targeted_test_ids: ["updated-1", "updated-2"],
    regenerated_test_ids: ["updated-1", "updated-2"],
    preserved_passed_test_ids: [],
    unchanged_test_ids: [],
    test_plan: updatedPlanPayload,
  };

  const merged = mergeRegenerationResponse(currentPlan, response);
  assert.equal(merged.test_plan, response.test_plan);
  assert.equal(merged.test_cases_count, 2);
  assert.equal(merged.summary, "Updated summary");
  assert.equal(merged.updated_at, "2026-01-01T00:00:00Z");

  const authoritativeFromServer: TestPlanDetail = {
    ...merged,
    updated_at: "2026-01-02T12:34:56Z",
  };
  const refreshedResult = await fetchRefreshedTestPlanDetail(
    "plan-1",
    currentPlan,
    response,
    async () => authoritativeFromServer,
  );
  assert.deepEqual(refreshedResult, {
    detail: authoritativeFromServer,
    refreshed: true,
  });

  const fallbackResult = await fetchRefreshedTestPlanDetail(
    "plan-1",
    currentPlan,
    response,
    async () => {
      throw new ApiError({
        message: "Temporary read timeout",
        status: null,
        category: "timeout_error",
        endpoint: "/api/test-plans/plan-1",
      });
    },
  );
  assert.deepEqual(fallbackResult, {
    detail: merged,
    refreshed: false,
  });

  await assert.rejects(
    () =>
      fetchRefreshedTestPlanDetail("plan-1", currentPlan, response, async () => {
        throw new ApiError({
          message: "Aborted",
          status: null,
          category: "aborted",
          endpoint: "/api/test-plans/plan-1",
        });
      }),
    (err: unknown) => err instanceof ApiError && err.category === "aborted",
  );
});
