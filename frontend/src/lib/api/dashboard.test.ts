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

const { getDashboardSummary } = await import("@/lib/api/dashboard");
const { API_TIMEOUT_MS } = await import("@/lib/api/config");
const { ApiError } = await import("@/lib/api/errors");

const SAMPLE_SUMMARY: DashboardSummaryResponse = {
  total_projects: 0,
  total_explorations: 0,
  total_test_plans: 0,
  total_test_cases: 0,
  total_executions: 0,
  execution_runs_by_status: {
    passed: 0,
    failed: 0,
    blocked: 0,
    partial: 0,
    error: 0,
    other: 0,
  },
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

const POPULATED_SUMMARY: DashboardSummaryResponse = {
  ...SAMPLE_SUMMARY,
  recent_explorations: [
    {
      id: "exploration-record-1",
      project_id: "project-1",
      exploration_id: "exploration-1",
      url: "https://example.com",
      scope: "public pages",
      status: "completed",
      inspection_performed: true,
      authentication_required: false,
      pages_count: 2,
      links_count: 3,
      forms_count: 1,
      run_id: null,
      steps_taken: null,
      duration_seconds: null,
      created_at: "2026-12-14T10:00:00Z",
      updated_at: "2026-12-14T10:05:00Z",
    },
  ],
  recent_executions: [
    {
      id: "execution-record-1",
      project_id: "project-1",
      exploration_record_id: "exploration-record-1",
      test_plan_record_id: null,
      execution_id: "execution-1",
      exploration_id: "exploration-1",
      url: "https://example.com",
      status: "partial",
      requested_test_ids: ["test-1"],
      total_requested: 1,
      attempted_count: 1,
      completed_count: 0,
      executed_count: 1,
      passed_count: 0,
      failed_count: 0,
      assertion_failure_count: 0,
      blocked_count: 0,
      automation_error_count: 0,
      executed_assertions_count: 0,
      skipped_or_unsupported_assertions_count: 0,
      event_loop_class: null,
      total_duration_ms: 125.5,
      created_at: "2026-12-14T10:10:00Z",
      updated_at: "2026-12-14T10:11:00Z",
    },
  ],
};

function createJsonResponse(status: number, body: unknown, statusText = "OK"): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

test("getDashboardSummary requests the endpoint and parses the exact response shape", async (t) => {
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return createJsonResponse(200, SAMPLE_SUMMARY);
  }) as typeof fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const summary = await getDashboardSummary();

  assert.deepEqual(summary, SAMPLE_SUMMARY);
  assert.equal(calls.length, 1);
  assert.equal(calls[0]?.init?.method, "GET");
  assert.equal(new URL(calls[0]!.url).pathname, "/api/dashboard/summary");
  assert.deepEqual(summary.recent_explorations, []);
  assert.deepEqual(summary.recent_executions, []);
});

test("getDashboardSummary returns populated recent records with nullable fields", async (t) => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    createJsonResponse(200, POPULATED_SUMMARY)) as typeof fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const summary = await getDashboardSummary();

  assert.deepEqual(summary.recent_explorations, POPULATED_SUMMARY.recent_explorations);
  assert.deepEqual(summary.recent_executions, POPULATED_SUMMARY.recent_executions);
});

test("getDashboardSummary uses the READ timeout and forwards AbortSignal cancellation", async (t) => {
  const originalFetch = globalThis.fetch;
  const originalSetTimeout = globalThis.setTimeout;
  const recordedTimeouts: number[] = [];
  t.after(() => {
    globalThis.fetch = originalFetch;
    globalThis.setTimeout = originalSetTimeout;
  });

  globalThis.setTimeout = ((
    handler: TimerHandler,
    timeout?: number,
    ...args: unknown[]
  ) => {
    if (typeof timeout === "number") {
      recordedTimeouts.push(timeout);
    }
    return originalSetTimeout(handler, timeout, ...args);
  }) as typeof setTimeout;
  globalThis.fetch = (async () => createJsonResponse(200, SAMPLE_SUMMARY)) as typeof fetch;

  await getDashboardSummary();
  assert.ok(recordedTimeouts.includes(API_TIMEOUT_MS.READ));

  let fetchSignal: AbortSignal | undefined;
  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      fetchSignal = init?.signal ?? undefined;
      init?.signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
    })) as typeof fetch;
  const controller = new AbortController();
  const pendingRequest = getDashboardSummary({ signal: controller.signal });
  controller.abort();

  await assert.rejects(pendingRequest, (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.category, "aborted");
    assert.equal(error.endpoint, "/api/dashboard/summary");
    return true;
  });
  assert.equal(fetchSignal?.aborted, true);
});

test("getDashboardSummary preserves HTTP errors, including 503", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  for (const [status, statusText] of [
    [404, "Not Found"],
    [503, "Service Unavailable"],
  ] as const) {
    globalThis.fetch = (async () =>
      createJsonResponse(status, { detail: "Request failed." }, statusText)) as typeof fetch;

    await assert.rejects(getDashboardSummary(), (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, status);
      assert.equal(error.category, "http_error");
      assert.equal(error.endpoint, "/api/dashboard/summary");
      return true;
    });
  }
});

test("getDashboardSummary classifies network errors and timeouts", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  globalThis.fetch = (async () => {
    throw new TypeError("fetch failed");
  }) as typeof fetch;
  await assert.rejects(getDashboardSummary(), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.category, "network_error");
    assert.equal(error.status, null);
    return true;
  });

  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
    })) as typeof fetch;
  await assert.rejects(
    getDashboardSummary({ timeoutMs: 20 }),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.category, "timeout_error");
      assert.equal(error.status, null);
      return true;
    },
  );
});
