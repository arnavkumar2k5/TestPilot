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

// Resolve `@/*` TypeScript path aliases cleanly for Node's built-in TypeScript test runner
// without relying on @types/node v24+ declarations (package.json pins @types/node ^20).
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
  deriveLinkedTestPlanState,
  evaluateGenerationGuard,
  formatExplorationDetailError,
  formatOptionalInteger,
  formatOptionalMetadataText,
  requiresOverwriteConfirmation,
} = await import("@/components/explorations/explorationDetail");
const { ApiError } = await import("@/lib/api/errors");

const SAMPLE_PLAN_SUMMARY = {
  id: "33333333-3333-4333-8333-333333333333",
  project_id: "22222222-2222-4222-8222-222222222222",
  exploration_record_id: "11111111-1111-4111-8111-111111111111",
  exploration_id: "exp_abc12345",
  url: "https://example.com/",
  scope: "Verify core public pages",
  model: "gemini-3.5-flash-lite",
  inspection_performed: true,
  exploration_status: "completed",
  status: "proposed",
  summary: "Generated checks for homepage and login.",
  test_cases_count: 6,
  created_at: "2026-12-14T10:00:00Z",
  updated_at: "2026-12-14T10:01:00Z",
};

test("formatExplorationDetailError maps 404, 422, 503, timeout, network, server, and unknown errors safely", () => {
  const err404 = formatExplorationDetailError(
    new ApiError({
      message: "Exploration 'exp_missing' was not found in database row 42.",
      status: 404,
      category: "http_error",
      endpoint: "/api/explorations/exp_missing",
    }),
  );
  assert.equal(err404.status, 404);
  assert.equal(err404.title, "Saved exploration not found");
  assert.equal(err404.message.includes("database row 42"), false);

  const err422 = formatExplorationDetailError(
    new ApiError({
      message: "IncompleteExplorationError: raw stack detail /app/db/repo.py",
      status: 422,
      category: "validation_error",
      endpoint: "/api/explorations/exp_failed",
    }),
  );
  assert.equal(err422.status, 422);
  assert.equal(err422.title, "Exploration cannot be inspected");
  assert.match(err422.message, /failed or incomplete/i);
  assert.equal(err422.message.includes("repo.py"), false);

  const err503 = formatExplorationDetailError(
    new ApiError({
      message: "postgres://user:secret@db.internal:5432 failed",
      status: 503,
      category: "http_error",
      endpoint: "/api/explorations/exp_abc12345",
    }),
  );
  assert.equal(err503.status, 503);
  assert.match(err503.message, /PostgreSQL/i);
  assert.equal(err503.message.includes("secret"), false);
  assert.equal(err503.message.includes("db.internal"), false);

  const errTimeout = formatExplorationDetailError(
    new ApiError({
      message: "Timed out after 10s",
      status: null,
      category: "timeout_error",
      endpoint: "/api/explorations/exp_abc12345",
    }),
  );
  assert.equal(errTimeout.category, "timeout_error");
  assert.match(errTimeout.title, /timed out/i);

  const errNetwork = formatExplorationDetailError(
    new ApiError({
      message: "ECONNREFUSED 127.0.0.1:8000",
      status: null,
      category: "network_error",
      endpoint: "/api/explorations/exp_abc12345",
    }),
  );
  assert.equal(errNetwork.category, "network_error");
  assert.equal(errNetwork.title, "Backend unavailable");
  assert.equal(errNetwork.message.includes("127.0.0.1"), false);

  const err500 = formatExplorationDetailError(
    new ApiError({
      message: "Traceback (most recent call last): secret_token=abc",
      status: 500,
      category: "http_error",
      endpoint: "/api/explorations/exp_abc12345",
    }),
  );
  assert.equal(err500.status, 500);
  assert.equal(err500.title, "Saved exploration unavailable");
  assert.equal(err500.message.includes("Traceback"), false);
  assert.equal(err500.message.includes("secret_token"), false);

  const errUnknown = formatExplorationDetailError(
    new Error("Sensitive exception stack at /Users/admin/.env"),
  );
  assert.equal(errUnknown.status, null);
  assert.equal(errUnknown.category, null);
  assert.equal(errUnknown.title, "Saved exploration unavailable");
  assert.equal(errUnknown.message.includes(".env"), false);
  assert.equal(errUnknown.message.includes("Sensitive exception"), false);
});

test("formatExplorationDetailError masks raw details across remaining ApiError categories", () => {
  for (const status of [400, 401, 403, 502]) {
    const rawSecret = `bearer_token=xyz_secret_status_${status}`;
    const formatted = formatExplorationDetailError(
      new ApiError({
        message: rawSecret,
        status,
        category: "http_error",
        endpoint: "/api/explorations/exp_abc12345",
        rawDetail: { internal: rawSecret },
      }),
    );
    assert.equal(formatted.status, status);
    assert.equal(formatted.message.includes(rawSecret), false);
  }
});

test("deriveLinkedTestPlanState handles loading, known_none, known_exists, and fail-closed errors", () => {
  assert.deepEqual(deriveLinkedTestPlanState({ loading: true }), {
    status: "loading",
    plan: null,
    errorMessage: null,
  });

  assert.deepEqual(
    deriveLinkedTestPlanState({
      loading: false,
      response: { items: [], total: 0 },
    }),
    {
      status: "known_none",
      plan: null,
      errorMessage: null,
    },
  );

  assert.deepEqual(
    deriveLinkedTestPlanState({
      loading: false,
      response: { items: [SAMPLE_PLAN_SUMMARY], total: 1 },
    }),
    {
      status: "known_exists",
      plan: SAMPLE_PLAN_SUMMARY,
      errorMessage: null,
    },
  );

  const lookupErr = deriveLinkedTestPlanState({
    loading: false,
    error: new ApiError({
      message: "postgres password=secret_value",
      status: 503,
      category: "http_error",
      endpoint: "/api/test-plans",
    }),
  });
  assert.equal(lookupErr.status, "lookup_error");
  assert.equal(lookupErr.plan, null);
  assert.match(lookupErr.errorMessage ?? "", /PostgreSQL/i);
  assert.equal((lookupErr.errorMessage ?? "").includes("secret_value"), false);

  // Unknown (missing response and missing error) must never be treated as known_none.
  const unknownState = deriveLinkedTestPlanState({ loading: false });
  assert.equal(unknownState.status, "lookup_error");
  assert.equal(unknownState.plan, null);

  // Inconsistent response (items empty while total > 0) must also fail closed.
  const inconsistentState = deriveLinkedTestPlanState({
    loading: false,
    response: { items: [], total: 1 },
  });
  assert.equal(inconsistentState.status, "lookup_error");
  assert.equal(inconsistentState.plan, null);

  // Inconsistent response (non-empty items with total 0) must fail closed.
  const nonEmptyZeroTotal = deriveLinkedTestPlanState({
    loading: false,
    response: { items: [SAMPLE_PLAN_SUMMARY], total: 0 },
  });
  assert.equal(nonEmptyZeroTotal.status, "lookup_error");
  assert.equal(nonEmptyZeroTotal.plan, null);

  // Inconsistent response (total smaller than items.length) must fail closed.
  const totalSmallerThanItems = deriveLinkedTestPlanState({
    loading: false,
    response: {
      items: [SAMPLE_PLAN_SUMMARY, { ...SAMPLE_PLAN_SUMMARY, id: "44444444-4444-4444-8444-444444444444" }],
      total: 1,
    },
  });
  assert.equal(totalSmallerThanItems.status, "lookup_error");
  assert.equal(totalSmallerThanItems.plan, null);
});

test("evaluateGenerationGuard enforces linked-plan checks and overwrite confirmation", () => {
  // Initial generation allowed only when lookup confirmed no existing plan.
  const initialGuard = evaluateGenerationGuard({
    linkedPlanStatus: "known_none",
    overwriteConfirmed: false,
    hasExplorationId: true,
  });
  assert.deepEqual(initialGuard, {
    allowed: true,
    requiresOverwriteConfirmation: false,
    blockedReason: null,
    helperMessage: null,
  });

  // Existing plan requires explicit confirmation before generation.
  const unconfirmedOverwrite = evaluateGenerationGuard({
    linkedPlanStatus: "known_exists",
    overwriteConfirmed: false,
    hasExplorationId: true,
  });
  assert.equal(unconfirmedOverwrite.allowed, false);
  assert.equal(unconfirmedOverwrite.requiresOverwriteConfirmation, true);
  assert.equal(
    unconfirmedOverwrite.blockedReason,
    "overwrite_confirmation_required",
  );

  const confirmedOverwrite = evaluateGenerationGuard({
    linkedPlanStatus: "known_exists",
    overwriteConfirmed: true,
    hasExplorationId: true,
  });
  assert.equal(confirmedOverwrite.allowed, true);
  assert.equal(confirmedOverwrite.requiresOverwriteConfirmation, true);
  assert.equal(confirmedOverwrite.blockedReason, null);

  // Loading, lookup_error, and unknown must block generation even if confirmed.
  const loadingGuard = evaluateGenerationGuard({
    linkedPlanStatus: "loading",
    overwriteConfirmed: true,
    hasExplorationId: true,
  });
  assert.equal(loadingGuard.allowed, false);
  assert.equal(loadingGuard.blockedReason, "lookup_loading");

  const errorGuard = evaluateGenerationGuard({
    linkedPlanStatus: "lookup_error",
    overwriteConfirmed: true,
    hasExplorationId: true,
  });
  assert.equal(errorGuard.allowed, false);
  assert.equal(errorGuard.blockedReason, "lookup_error");

  const unknownGuard = evaluateGenerationGuard({
    linkedPlanStatus: "unknown",
    overwriteConfirmed: true,
    hasExplorationId: true,
  });
  assert.equal(unknownGuard.allowed, false);
  assert.equal(unknownGuard.blockedReason, "lookup_unknown");

  assert.equal(requiresOverwriteConfirmation("known_exists"), true);
  assert.equal(requiresOverwriteConfirmation("known_none"), false);
  assert.equal(requiresOverwriteConfirmation("unknown"), false);

  // Missing exploration ID or active operation blocks generation.
  assert.equal(
    evaluateGenerationGuard({
      linkedPlanStatus: "known_none",
      overwriteConfirmed: false,
      hasExplorationId: false,
    }).blockedReason,
    "missing_exploration_id",
  );
  assert.equal(
    evaluateGenerationGuard({
      linkedPlanStatus: "known_none",
      overwriteConfirmed: false,
      hasExplorationId: true,
      isGenerating: true,
    }).blockedReason,
    "operation_in_progress",
  );
});

test("metadata formatting helpers handle nullable, missing, and valid values safely", () => {
  assert.equal(formatOptionalInteger(14), "14");
  assert.equal(formatOptionalInteger(0), "0");
  assert.equal(formatOptionalInteger(null), "Not available");
  assert.equal(formatOptionalInteger(undefined, "Not recorded"), "Not recorded");
  assert.equal(formatOptionalInteger(Number.NaN), "Not available");
  assert.equal(formatOptionalInteger(Number.POSITIVE_INFINITY), "Not available");

  assert.equal(formatOptionalMetadataText("  run_abc123  "), "run_abc123");
  assert.equal(formatOptionalMetadataText(""), "Not available");
  assert.equal(formatOptionalMetadataText("   "), "Not available");
  assert.equal(formatOptionalMetadataText(null), "Not available");
  assert.equal(formatOptionalMetadataText(undefined, "None"), "None");
});
