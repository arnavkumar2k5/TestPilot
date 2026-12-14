import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

import type { DashboardSummaryResponse } from "@/lib/types/testpilot";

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
  formatDashboardCount,
  formatDashboardError,
  getDashboardMetrics,
  getDashboardStatusCount,
  getExecutionRunBreakdown,
  getExecutionRunPercentage,
  getExecutionRunTotal,
  getTestCaseOutcomeBreakdown,
  getTestCaseOutcomeTotal,
  hasDashboardActivity,
} = await import("@/lib/dashboard/summary");
const { ApiError } = await import("@/lib/api/errors");

const EMPTY_EXECUTION_COUNTS = {
  passed: 0,
  failed: 0,
  blocked: 0,
  partial: 0,
  error: 0,
  other: 0,
};

const EMPTY_SUMMARY: DashboardSummaryResponse = {
  total_projects: 0,
  total_explorations: 0,
  total_test_plans: 0,
  total_test_cases: 0,
  total_executions: 0,
  execution_runs_by_status: EMPTY_EXECUTION_COUNTS,
  test_case_outcomes: {
    passed: 0,
    failed: 0,
    blocked: 0,
    skipped: 0,
    error: 0,
    other: 0,
  },
  recent_explorations: [],
  recent_executions: [],
};

test("formats zero and grouped counts safely", () => {
  assert.equal(formatDashboardCount(0, "en-US"), "0");
  assert.equal(formatDashboardCount(12345, "en-US"), "12,345");
  assert.equal(formatDashboardCount(Number.NaN, "en-US"), "—");
});

test("derives execution totals and percentages with zero-safe behavior", () => {
  assert.equal(getExecutionRunTotal(EMPTY_EXECUTION_COUNTS), 0);
  assert.equal(getExecutionRunPercentage(EMPTY_EXECUTION_COUNTS, "passed"), 0);

  const counts = {
    passed: 3,
    failed: 1,
    blocked: 0,
    partial: 0,
    error: 0,
    other: 0,
  };
  assert.equal(getExecutionRunTotal(counts), 4);
  assert.equal(getExecutionRunPercentage(counts, "passed"), 75);
});

test("builds metric cards and status breakdowns from dashboard response data", () => {
  const summary: DashboardSummaryResponse = {
    ...EMPTY_SUMMARY,
    total_projects: 4,
    total_explorations: 8,
    total_test_plans: 5,
    total_test_cases: 20,
    total_executions: 6,
    execution_runs_by_status: {
      passed: 3,
      failed: 1,
      blocked: 1,
      partial: 1,
      error: 0,
      other: 0,
    },
    test_case_outcomes: {
      passed: 5,
      failed: 2,
      blocked: 1,
      skipped: 1,
      error: 1,
      other: 0,
    },
  };

  assert.deepEqual(
    getDashboardMetrics(summary).map(({ label, value }) => [label, value]),
    [
      ["Total Projects", "4"],
      ["Total Explorations", "8"],
      ["Total Test Plans", "5"],
      ["Total Test Cases", "20"],
      ["Total Executions", "6"],
    ],
  );
  assert.deepEqual(
    getExecutionRunBreakdown(summary.execution_runs_by_status).map(
      ({ key, count, percentage }) => [
        key,
        count,
        Number(percentage.toFixed(1)),
      ],
    ),
    [
      ["passed", 3, 50],
      ["failed", 1, 16.7],
      ["blocked", 1, 16.7],
      ["partial", 1, 16.7],
      ["error", 0, 0],
      ["other", 0, 0],
    ],
  );
  assert.equal(getTestCaseOutcomeTotal(summary.test_case_outcomes), 10);
  assert.deepEqual(
    getTestCaseOutcomeBreakdown(summary.test_case_outcomes).map(
      ({ key, count, percentage }) => [key, count, percentage],
    ),
    [
      ["passed", 5, 50],
      ["failed", 2, 20],
      ["blocked", 1, 10],
      ["skipped", 1, 10],
      ["error", 1, 10],
      ["other", 0, 0],
    ],
  );
});

test("identifies empty dashboard activity and keeps zero breakdowns safe", () => {
  assert.equal(hasDashboardActivity(EMPTY_SUMMARY), false);
  assert.deepEqual(
    getTestCaseOutcomeBreakdown(EMPTY_SUMMARY.test_case_outcomes).map(
      ({ count, percentage }) => [count, percentage],
    ),
    Array.from({ length: 6 }, () => [0, 0]),
  );

  assert.equal(
    hasDashboardActivity({
      ...EMPTY_SUMMARY,
      total_explorations: 1,
    }),
    true,
  );
});

test("unknown and known status values use the corresponding count or other bucket", () => {
  const counts = {
    passed: 2,
    failed: 1,
    blocked: 0,
    partial: 0,
    error: 0,
    other: 4,
  };
  assert.equal(getDashboardStatusCount(counts, "passed"), 2);
  assert.equal(getDashboardStatusCount(counts, "future_status"), 4);
});

test("dashboard errors are mapped to safe messages without exposing backend details", () => {
  const unavailable = formatDashboardError(
    new ApiError({
      message: "private database detail",
      status: 503,
      category: "http_error",
      endpoint: "/api/dashboard/summary",
    }),
  );
  assert.equal(unavailable.status, 503);
  assert.equal(unavailable.category, "http_error");
  assert.match(unavailable.message, /database is not configured or is temporarily unavailable/i);
  assert.doesNotMatch(unavailable.message, /private database detail/);

  const timeout = formatDashboardError(
    new ApiError({
      message: "private timeout detail",
      status: null,
      category: "timeout_error",
      endpoint: "/api/dashboard/summary",
    }),
  );
  assert.equal(timeout.category, "timeout_error");
  assert.doesNotMatch(timeout.message, /private timeout detail/);

  const unexpected = formatDashboardError(new Error("secret internal message"));
  assert.equal(unexpected.status, null);
  assert.equal(unexpected.category, null);
  assert.doesNotMatch(unexpected.message, /secret internal message/);
});

test("network and aborted errors use safe dashboard messages", () => {
  for (const [category, expectedMessage] of [
    ["network_error", /could not reach the backend/i],
    ["aborted", /request was cancelled/i],
  ] as const) {
    const formatted = formatDashboardError(
      new ApiError({
        message: "private transport detail",
        status: null,
        category,
        endpoint: "/api/dashboard/summary",
      }),
    );

    assert.match(formatted.message, expectedMessage);
    assert.doesNotMatch(formatted.message, /private transport detail/);
  }
});
test("429 and generic HTTP 5xx errors use safe dashboard messages", () => {
  for (const [status, expectedMessage] of [
    [429, /rate-limiting requests/i],
    [500, /backend could not load dashboard data/i],
  ] as const) {
    const formatted = formatDashboardError(
      new ApiError({
        message: "private server detail",
        status,
        category: "http_error",
        endpoint: "/api/dashboard/summary",
      }),
    );

    assert.equal(formatted.status, status);
    assert.match(formatted.message, expectedMessage);
    assert.doesNotMatch(formatted.message, /private server detail/);
  }
});
