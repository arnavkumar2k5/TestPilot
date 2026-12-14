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

const { listExplorations } = await import("@/lib/api/explorations");
const { API_TIMEOUT_MS } = await import("@/lib/api/config");
const { ApiError } = await import("@/lib/api/errors");

function createJsonResponse(status: number, body: unknown, statusText = "OK"): Response {
  const serialized = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text: async () => serialized,
  } as unknown as Response;
}

const SAMPLE_EXPLORATION_ITEM = {
  id: "11111111-1111-4111-8111-111111111111",
  project_id: "22222222-2222-4222-8222-222222222222",
  exploration_id: "exp_abc123",
  url: "https://example.com/",
  scope: "Verify core public pages",
  status: "completed",
  inspection_performed: true,
  authentication_required: false,
  pages_count: 3,
  links_count: 5,
  forms_count: 1,
  run_id: "run_123",
  steps_taken: 4,
  duration_seconds: 12.5,
  created_at: "2026-12-14T10:00:00Z",
  updated_at: "2026-12-14T10:01:00Z",
};

test("listExplorations requests default URL and parses PaginatedExplorationsResponse", async (t) => {
  const capturedCalls: Array<{ url: string; init?: RequestInit }> = [];
  const originalFetch = globalThis.fetch;

  const payload = {
    items: [SAMPLE_EXPLORATION_ITEM],
    total: 1,
    limit: 20,
    offset: 0,
    has_more: false,
  };

  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    capturedCalls.push({ url: String(input), init });
    return createJsonResponse(200, payload);
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const result = await listExplorations();
  assert.equal(capturedCalls.length, 1);
  assert.equal(capturedCalls[0]?.init?.method, "GET");
  const requestUrl = new URL(capturedCalls[0]!.url);
  assert.equal(requestUrl.pathname, "/api/explorations");
  assert.equal(requestUrl.search, "");
  assert.deepEqual(result, payload);
});

test("listExplorations serializes project_id, status, limit, and offset filters", async (t) => {
  const capturedUrls: string[] = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = (async (input: string | URL | Request) => {
    capturedUrls.push(String(input));
    return createJsonResponse(200, {
      items: [],
      total: 0,
      limit: 50,
      offset: 20,
      has_more: false,
    });
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  await listExplorations({
    project_id: "22222222-2222-4222-8222-222222222222",
    status: "partial",
    limit: 50,
    offset: 20,
  });

  assert.equal(capturedUrls.length, 1);
  const requestUrl = new URL(capturedUrls[0]!);
  assert.equal(requestUrl.pathname, "/api/explorations");
  assert.equal(
    requestUrl.searchParams.get("project_id"),
    "22222222-2222-4222-8222-222222222222",
  );
  assert.equal(requestUrl.searchParams.get("status"), "partial");
  assert.equal(requestUrl.searchParams.get("limit"), "50");
  assert.equal(requestUrl.searchParams.get("offset"), "20");
});

test("listExplorations omits undefined and blank optional query parameters", async (t) => {
  const capturedUrls: string[] = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = (async (input: string | URL | Request) => {
    capturedUrls.push(String(input));
    return createJsonResponse(200, {
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  await listExplorations({
    project_id: undefined,
    status: "   ",
    limit: undefined,
    offset: 0,
  });

  assert.equal(capturedUrls.length, 1);
  const requestUrl = new URL(capturedUrls[0]!);
  assert.equal(requestUrl.searchParams.has("project_id"), false);
  assert.equal(requestUrl.searchParams.has("status"), false);
  assert.equal(requestUrl.searchParams.has("limit"), false);
  assert.equal(requestUrl.searchParams.get("offset"), "0");
});

test("listExplorations uses default read timeout and forwards caller timeout and signal", async (t) => {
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

  globalThis.fetch = (async () =>
    createJsonResponse(200, {
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    })) as typeof fetch;

  await listExplorations();
  assert.ok(recordedTimeouts.includes(API_TIMEOUT_MS.READ));

  // Verify caller-provided timeoutMs overrides the default read timeout.
  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
    })) as typeof fetch;

  await assert.rejects(
    () => listExplorations(undefined, { timeoutMs: 25 }),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.category, "timeout_error");
      assert.equal(err.endpoint, "/api/explorations");
      return true;
    },
  );

  // Verify caller-provided AbortSignal cancels the request cleanly.
  const controller = new AbortController();
  const pending = listExplorations(undefined, { signal: controller.signal });
  controller.abort();

  await assert.rejects(
    () => pending,
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.category, "aborted");
      assert.equal(err.endpoint, "/api/explorations");
      return true;
    },
  );
});

test("listExplorations surfaces HTTP 422 validation errors and HTTP 503 unavailable errors as ApiError", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  globalThis.fetch = (async () =>
    createJsonResponse(
      422,
      {
        detail: [
          {
            loc: ["query", "project_id"],
            msg: "Input should be a valid UUID",
            type: "uuid_parsing",
          },
        ],
      },
      "Unprocessable Entity",
    )) as typeof fetch;

  await assert.rejects(
    () => listExplorations({ project_id: "not-a-uuid" }),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 422);
      assert.equal(err.category, "validation_error");
      assert.equal(err.validationErrors.length, 1);
      assert.match(err.message, /project_id: Input should be a valid UUID/);
      return true;
    },
  );

  globalThis.fetch = (async () =>
    createJsonResponse(
      503,
      { detail: "PostgreSQL persistence is not configured or unavailable." },
      "Service Unavailable",
    )) as typeof fetch;

  await assert.rejects(
    () => listExplorations(),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 503);
      assert.equal(err.category, "http_error");
      assert.equal(err.message, "PostgreSQL persistence is not configured or unavailable.");
      return true;
    },
  );
});

test("listExplorations preserves caller-provided query overrides", async (t) => {
  const capturedUrls: string[] = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = (async (input: string | URL | Request) => {
    capturedUrls.push(String(input));
    return createJsonResponse(200, {
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
      has_more: false,
    });
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  await listExplorations(
    { status: "completed", limit: 20, offset: 5 },
    {
      query: {
        limit: 10,
        status: "partial",
        custom_tag: "override-check",
      },
    },
  );

  assert.equal(capturedUrls.length, 1);
  const requestUrl = new URL(capturedUrls[0]!);
  assert.equal(requestUrl.searchParams.get("limit"), "10");
  assert.equal(requestUrl.searchParams.get("status"), "partial");
  assert.equal(requestUrl.searchParams.get("offset"), "5");
  assert.equal(requestUrl.searchParams.get("custom_tag"), "override-check");
});
