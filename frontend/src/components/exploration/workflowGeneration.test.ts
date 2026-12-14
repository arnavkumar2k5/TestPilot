import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

const FRONTEND_SRC_DIR = path.resolve(process.cwd(), "src");

type ResolveResult = { url: string; shortCircuit?: boolean };
type NextResolve = (specifier: string, context: unknown) => ResolveResult;
type RegisterHooksFn = (hooks: {
  resolve: (specifier: string, context: unknown, nextResolve: NextResolve) => ResolveResult;
}) => void;

const registerHooks = (nodeModule as unknown as { registerHooks?: RegisterHooksFn }).registerHooks;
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
  DEFAULT_WORKFLOW_MODE,
  MAX_SELECTED_TESTS,
  WORKFLOW_MODE_OPTIONS,
  deriveCombinedResponseOutcome,
  filterEligibleTestIds,
  formatCombinedWorkflowError,
  formatUrlOnlyGenerationError,
  getTestPlanExecutionCapability,
  getWorkflowModeOption,
  isAbortError,
  isExecutableTestCase,
  parseWorkflowMode,
} = await import("@/components/exploration/workflowGeneration");
const { ApiError } = await import("@/lib/api/errors");

function makeExploration(overrides: Record<string, unknown> = {}) {
  return {
    exploration_id: "exp_abc123456789",
    url: "https://example.com/",
    title: "Example",
    description: null,
    pages: [],
    navigation: [],
    links: [],
    buttons: [],
    forms: [],
    interactive_elements: [],
    page_sections: [],
    discovered_routes: ["/"],
    exploration_summary: "Inspected homepage.",
    inspection_performed: true,
    status: "completed" as const,
    authentication_required: false,
    accessibility_notes: [],
    unavailable_or_undiscovered: [],
    run_id: "run_1",
    steps_taken: 3,
    duration_seconds: 5.2,
    ...overrides,
  };
}

function makeTestCase(overrides: Record<string, unknown> = {}) {
  return {
    test_id: "TC-001",
    name: "Homepage title check",
    title: "Homepage title check",
    description: "Verify homepage renders heading cleanly.",
    page_url: "https://example.com/",
    category: "ui" as const,
    priority: "high" as const,
    preconditions: [],
    steps: ["Open https://example.com/"],
    expected_result: "Heading is visible.",
    locator_hints: ["h1:has-text('Example Domain')"],
    execution_readiness: "deterministic_executable" as const,
    manual_review_required: false,
    manual_review_reason: null,
    verification_status: "proposed" as const,
    referenced_elements: ["Example Domain"],
    verification_instructions: null,
    assumptions: [],
    ...overrides,
  };
}

function makeTestPlan(overrides: Record<string, unknown> = {}) {
  return {
    exploration_id: "exp_abc123456789",
    url: "https://example.com/",
    scope: "Core checks",
    model: "gemini-3.5-flash-lite",
    inspection_performed: true,
    exploration_status: "completed" as const,
    status: "proposed" as const,
    disclaimer: "Proposed disclaimer",
    summary: "Generated test plan summary.",
    test_cases: [makeTestCase()],
    ...overrides,
  };
}

test("workflow mode options, lookup, and parsing support combined, explore_only, and url_only", () => {
  assert.equal(DEFAULT_WORKFLOW_MODE, "combined");
  assert.deepEqual(
    WORKFLOW_MODE_OPTIONS.map((opt) => opt.value),
    ["combined", "explore_only", "url_only"],
  );
  assert.equal(getWorkflowModeOption("url_only").shortLabel, "URL-Only");
  assert.equal(parseWorkflowMode("COMBINED"), "combined");
  assert.equal(parseWorkflowMode(" explore_only "), "explore_only");
  assert.equal(parseWorkflowMode("url_only"), "url_only");
  assert.equal(parseWorkflowMode("unknown-mode"), "combined");
  assert.equal(parseWorkflowMode(null), "combined");
});

test("formatUrlOnlyGenerationError and formatCombinedWorkflowError mask backend internals and handle all categories", () => {
  const validationErr = new ApiError({
    message: "raw pydantic secret=leak traceback",
    status: 422,
    category: "validation_error",
    endpoint: "/api/tests/generate",
    validationErrors: [
      { loc: ["body", "url"], msg: "raw internal url error", type: "value_error" },
      { loc: ["body", "scope"], msg: "raw internal scope error", type: "string_too_short" },
    ],
  });
  const urlErr = formatUrlOnlyGenerationError(validationErr);
  assert.equal(urlErr.status, 422);
  assert.equal(urlErr.message.includes("secret=leak"), false);
  assert.deepEqual(urlErr.details, [
    "Target Website URL must be a valid public HTTP or HTTPS URL.",
    "Testing scope must contain at least 2 non-whitespace characters.",
  ]);

  const conflictErr = formatCombinedWorkflowError(
    new ApiError({
      message: "internal inflight key dump",
      status: 409,
      category: "http_error",
      endpoint: "/api/tests/inspect-and-generate",
    }),
  );
  assert.equal(conflictErr.status, 409);
  assert.equal(conflictErr.title, "Duplicate exploration in progress");
  assert.equal(conflictErr.message.includes("inflight key"), false);

  const timeoutCombined = formatCombinedWorkflowError(
    new ApiError({
      message: "timed out after 300s internal",
      status: null,
      category: "timeout_error",
      endpoint: "/api/tests/inspect-and-generate",
    }),
  );
  assert.equal(timeoutCombined.category, "timeout_error");
  assert.match(timeoutCombined.message, /Saved Explorations/i);

  const timeoutUrl = formatUrlOnlyGenerationError(
    new ApiError({
      message: "gemini key=secret timeout",
      status: 504,
      category: "timeout_error",
      endpoint: "/api/tests/generate",
    }),
  );
  assert.equal(timeoutUrl.status, 504);
  assert.equal(timeoutUrl.message.includes("secret"), false);

  const abortedErr = new DOMException("The user aborted a request.", "AbortError");
  assert.equal(isAbortError(abortedErr), true);
  assert.equal(formatUrlOnlyGenerationError(abortedErr).category, "aborted");
  assert.equal(formatCombinedWorkflowError(abortedErr).category, "aborted");

  const networkErr = formatCombinedWorkflowError(
    new ApiError({
      message: "connect ECONNREFUSED 127.0.0.1:8000",
      status: null,
      category: "network_error",
      endpoint: "/api/tests/inspect-and-generate",
    }),
  );
  assert.equal(networkErr.category, "network_error");
  assert.equal(networkErr.message.includes("127.0.0.1"), false);
});

test("deriveCombinedResponseOutcome handles complete, partial failure with saved exploration, and malformed payloads", () => {
  const exploration = makeExploration();
  const plan = makeTestPlan();

  const complete = deriveCombinedResponseOutcome({
    success: true,
    exploration_id: exploration.exploration_id,
    exploration,
    test_plan: plan,
    error: null,
  });
  assert.equal(complete.kind, "complete");
  if (complete.kind === "complete") {
    assert.equal(complete.explorationId, "exp_abc123456789");
    assert.equal(complete.testPlan.summary, plan.summary);
  }

  const partial = deriveCombinedResponseOutcome({
    success: false,
    exploration_id: exploration.exploration_id,
    exploration,
    test_plan: null,
    error: "Gemini failed with traceback sqlalchemy://user:pw@db",
  });
  assert.equal(partial.kind, "partial_exploration_saved");
  if (partial.kind === "partial_exploration_saved") {
    assert.equal(partial.explorationId, "exp_abc123456789");
    assert.equal(partial.message.includes("sqlalchemy"), false);
    assert.match(partial.message, /without re-running TinyFish/i);
  }

  assert.equal(deriveCombinedResponseOutcome(null).kind, "invalid_response");
  assert.equal(
    deriveCombinedResponseOutcome({
      success: true,
      exploration_id: exploration.exploration_id,
      exploration,
      test_plan: null,
      error: null,
    }).kind,
    "invalid_response",
  );
  assert.equal(
    deriveCombinedResponseOutcome({
      success: false,
      exploration_id: null,
      exploration: null,
      test_plan: null,
      error: "Exploration failed",
    }).kind,
    "invalid_response",
  );
});

test("getTestPlanExecutionCapability and filterEligibleTestIds enforce proposed_only, exploration ID, and selection rules", () => {
  const urlOnlyPlan = makeTestPlan({
    exploration_id: null,
    inspection_performed: false,
    exploration_status: null,
    test_cases: [
      makeTestCase({
        test_id: "TC-001",
        execution_readiness: "proposed_only",
        locator_hints: [],
      }),
    ],
  });
  const urlOnlyCap = getTestPlanExecutionCapability(urlOnlyPlan);
  assert.equal(urlOnlyCap.mode, "url_only_proposed");
  assert.equal(urlOnlyCap.canExecute, false);
  assert.equal(urlOnlyCap.showUpgradeAction, true);
  assert.match(urlOnlyCap.description, /proposed_only/i);

  const missingExpIdPlan = makeTestPlan({
    exploration_id: null,
    inspection_performed: true,
  });
  assert.equal(
    getTestPlanExecutionCapability(missingExpIdPlan).mode,
    "missing_exploration_id",
  );
  assert.equal(
    getTestPlanExecutionCapability(missingExpIdPlan, "exp_fallback123").mode,
    "ready",
  );

  const manualOnlyPlan = makeTestPlan({
    test_cases: [
      makeTestCase({
        test_id: "TC-001",
        execution_readiness: "manual_review_required",
        manual_review_required: true,
      }),
      makeTestCase({
        test_id: "TC-002",
        execution_readiness: "deterministic_executable",
        manual_review_required: true,
      }),
    ],
  });
  const noEligibleCap = getTestPlanExecutionCapability(manualOnlyPlan);
  assert.equal(noEligibleCap.mode, "no_eligible_tests");
  assert.equal(noEligibleCap.canExecute, false);

  const manyCases = Array.from({ length: 15 }, (_, idx) =>
    makeTestCase({
      test_id: `TC-${String(idx + 1).padStart(3, "0")}`,
      execution_readiness: idx === 0 ? "proposed_only" : "deterministic_executable",
      manual_review_required: false,
    }),
  );
  assert.equal(isExecutableTestCase(manyCases[0]!), false);
  assert.equal(isExecutableTestCase(manyCases[1]!), true);

  const filtered = filterEligibleTestIds(
    manyCases.map((tc) => tc.test_id).concat(["TC-002", "UNKNOWN"]),
    manyCases,
  );
  assert.equal(filtered.length, MAX_SELECTED_TESTS);
  assert.equal(filtered.includes("TC-001"), false);
  assert.equal(filtered[0], "TC-002");
  assert.equal(filtered[filtered.length - 1], "TC-013");
});
