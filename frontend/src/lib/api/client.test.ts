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

const { apiGet, apiPost } = await import("@/lib/api/client");
const { ApiError } = await import("@/lib/api/errors");

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function createSingleReadResponse(
  status: number,
  textProducer: () => Promise<string>,
  statusText = "OK",
): { response: Response; getReadCount: () => number } {
  let readCount = 0;
  const fakeResponse = {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text(): Promise<string> {
      readCount += 1;
      if (readCount > 1) {
        return Promise.reject(new Error("Body stream consumed more than once."));
      }
      return textProducer();
    },
  };
  return {
    response: fakeResponse as unknown as Response,
    getReadCount: () => readCount,
  };
}

test("completes when response headers arrive before a delayed body within timeout", async () => {
  const { response, getReadCount } = createSingleReadResponse(200, async () => {
    await sleep(30);
    return JSON.stringify({ status: "ok", version: "0.2.0" });
  });

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () => response) as typeof fetch;
  try {
    const data = await apiGet<{ status: string; version: string }>("/health", {
      timeoutMs: 400,
    });
    assert.deepEqual(data, { status: "ok", version: "0.2.0" });
    assert.equal(getReadCount(), 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("enforces internal timeout after headers arrive when response body stalls", async () => {
  const { response, getReadCount } = createSingleReadResponse(
    200,
    () => new Promise<string>(() => {}),
  );

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () => response) as typeof fetch;
  try {
    await assert.rejects(
      () =>
        apiGet("/api/executions/exec_stalled", {
          timeoutMs: 35,
        }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.category, "timeout_error");
        assert.equal(err.status, null);
        assert.equal(err.endpoint, "/api/executions/exec_stalled");
        return true;
      },
    );
    assert.equal(getReadCount(), 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("supports external AbortSignal cancellation after headers arrive during body consumption", async () => {
  const externalController = new AbortController();
  const { response, getReadCount } = createSingleReadResponse(
    200,
    () => new Promise<string>(() => {}),
  );

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () => response) as typeof fetch;
  const cancelTimer = setTimeout(() => externalController.abort(), 25);

  try {
    await assert.rejects(
      () =>
        apiGet("/api/test-plans/plan_slow_body", {
          timeoutMs: 5_000,
          signal: externalController.signal,
        }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.category, "aborted");
        assert.equal(err.status, null);
        assert.equal(err.endpoint, "/api/test-plans/plan_slow_body");
        return true;
      },
    );
    assert.equal(getReadCount(), 1);
  } finally {
    clearTimeout(cancelTimer);
    globalThis.fetch = originalFetch;
  }
});

test("parses FastAPI string, validation array, and structured execution persistence errors", async () => {
  const originalFetch = globalThis.fetch;
  try {
    // 1. FastAPI string detail (HTTP 404)
    const notFound = createSingleReadResponse(
      404,
      async () => JSON.stringify({ detail: "Test plan not found." }),
      "Not Found",
    );
    globalThis.fetch = (async () => notFound.response) as typeof fetch;
    await assert.rejects(
      () => apiGet("/api/test-plans/missing"),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 404);
        assert.equal(err.category, "http_error");
        assert.equal(err.message, "Test plan not found.");
        return true;
      },
    );
    assert.equal(notFound.getReadCount(), 1);

    // 2. Pydantic 422 validation array
    const invalid = createSingleReadResponse(
      422,
      async () =>
        JSON.stringify({
          detail: [{ loc: ["body", "url"], msg: "URL must use http or https", type: "value_error" }],
        }),
      "Unprocessable Content",
    );
    globalThis.fetch = (async () => invalid.response) as typeof fetch;
    await assert.rejects(
      () => apiPost("/api/explorations/run", { url: "ftp://bad.test" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 422);
        assert.equal(err.category, "validation_error");
        assert.equal(err.validationErrors.length, 1);
        assert.match(err.message, /url: URL must use http or https/);
        return true;
      },
    );
    assert.equal(invalid.getReadCount(), 1);

    // 3. Structured execution persistence conflict (HTTP 409 with persisted=false + execution_summary)
    const persistenceErr = createSingleReadResponse(
      409,
      async () =>
        JSON.stringify({
          detail: {
            error: "Locked past timeout.",
            error_category: "lock_timeout",
            persisted: false,
            execution_summary: {
              execution_id: "exec_12345678",
              exploration_id: "exp_12345678",
              url: "https://example.test/",
              requested_test_ids: ["TC-001"],
              total_requested: 1,
              attempted_count: 1,
              completed_count: 1,
              executed_count: 1,
              passed_count: 1,
              failed_count: 0,
              assertion_failure_count: 0,
              blocked_count: 0,
              automation_error_count: 0,
              executed_assertions_count: 1,
              skipped_or_unsupported_assertions_count: 0,
              event_loop_class: "ProactorEventLoop",
              total_duration_ms: 12.5,
              results: [],
            },
          },
        }),
      "Conflict",
    );
    globalThis.fetch = (async () => persistenceErr.response) as typeof fetch;
    await assert.rejects(
      () => apiPost("/api/tests/execute", { exploration_id: "exp_12345678", test_ids: ["TC-001"] }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 409);
        assert.equal(err.category, "lock_timeout");
        assert.equal(err.persisted, false);
        assert.equal(err.hasUnpersistedExecutionSummary, true);
        assert.equal(err.executionSummary?.execution_id, "exec_12345678");
        assert.equal(err.execution_summary?.passed_count, 1);
        return true;
      },
    );
    assert.equal(persistenceErr.getReadCount(), 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
