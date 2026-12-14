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

const { getProject, listProjectExplorations, listProjects } = await import(
  "@/lib/api/projects"
);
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

const SAMPLE_PROJECT = {
  id: "22222222-2222-4222-8222-222222222222",
  name: "example.com",
  base_url: "https://example.com/",
  normalized_origin: "https://example.com",
  hostname: "example.com",
  explorations_count: 3,
  test_plans_count: 2,
  executions_count: 5,
  created_at: "2026-12-14T10:00:00Z",
  updated_at: "2026-12-14T12:00:00Z",
};

const SAMPLE_EXPLORATION = {
  id: "11111111-1111-4111-8111-111111111111",
  project_id: "22222222-2222-4222-8222-222222222222",
  exploration_id: "exp_abc12345",
  url: "https://example.com/",
  scope: "Verify core public pages",
  status: "completed",
  inspection_performed: true,
  authentication_required: false,
  pages_count: 4,
  links_count: 8,
  forms_count: 1,
  run_id: "run_123",
  steps_taken: 5,
  duration_seconds: 14.2,
  created_at: "2026-12-14T10:00:00Z",
  updated_at: "2026-12-14T10:01:00Z",
};

test("listProjects sends default URL, serializes pagination, omits undefined params, and honors query overrides", async (t) => {
  const capturedCalls: Array<{ url: string; method?: string }> = [];
  const originalFetch = globalThis.fetch;

  const defaultPayload = {
    items: [SAMPLE_PROJECT],
    total: 1,
    limit: 20,
    offset: 0,
    has_more: false,
  };

  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    capturedCalls.push({ url: String(input), method: init?.method });
    return createJsonResponse(200, defaultPayload);
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const first = await listProjects();
  assert.deepEqual(first, defaultPayload);
  assert.equal(capturedCalls[0]?.method, "GET");
  const defaultUrl = new URL(capturedCalls[0]!.url);
  assert.equal(defaultUrl.pathname, "/api/projects");
  assert.equal(defaultUrl.search, "");

  await listProjects({ limit: undefined, offset: 40 });
  const pagedUrl = new URL(capturedCalls[1]!.url);
  assert.equal(pagedUrl.searchParams.has("limit"), false);
  assert.equal(pagedUrl.searchParams.get("offset"), "40");

  await listProjects(
    { limit: 20, offset: 0 },
    { query: { limit: 10, offset: 30 } },
  );
  const overrideUrl = new URL(capturedCalls[2]!.url);
  assert.equal(overrideUrl.searchParams.get("limit"), "10");
  assert.equal(overrideUrl.searchParams.get("offset"), "30");
});

test("getProject encodes project_id in URL and parses ProjectDetail", async (t) => {
  const capturedCalls: Array<{ url: string; method?: string }> = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    capturedCalls.push({ url: String(input), method: init?.method });
    return createJsonResponse(200, SAMPLE_PROJECT);
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const detail = await getProject(SAMPLE_PROJECT.id);
  assert.deepEqual(detail, SAMPLE_PROJECT);
  assert.equal(capturedCalls[0]?.method, "GET");
  assert.equal(
    new URL(capturedCalls[0]!.url).pathname,
    `/api/projects/${SAMPLE_PROJECT.id}`,
  );

  await getProject("project/with spaces");
  assert.equal(
    new URL(capturedCalls[1]!.url).pathname,
    "/api/projects/project%2Fwith%20spaces",
  );
});

test("listProjectExplorations hits /api/projects/{project_id}/explorations with pagination", async (t) => {
  const capturedUrls: string[] = [];
  const originalFetch = globalThis.fetch;

  const payload = {
    items: [SAMPLE_EXPLORATION],
    total: 1,
    limit: 15,
    offset: 5,
    has_more: false,
  };

  globalThis.fetch = (async (input: string | URL | Request) => {
    capturedUrls.push(String(input));
    return createJsonResponse(200, payload);
  }) as typeof fetch;

  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  const result = await listProjectExplorations(SAMPLE_PROJECT.id, {
    limit: 15,
    offset: 5,
  });
  assert.deepEqual(result, payload);
  const requestUrl = new URL(capturedUrls[0]!);
  assert.equal(
    requestUrl.pathname,
    `/api/projects/${SAMPLE_PROJECT.id}/explorations`,
  );
  assert.equal(requestUrl.searchParams.get("limit"), "15");
  assert.equal(requestUrl.searchParams.get("offset"), "5");
});

test("project API functions use READ timeout, support timeout override, AbortSignal, and network errors", async (t) => {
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

  await listProjects();
  await listProjectExplorations(SAMPLE_PROJECT.id);
  assert.equal(
    recordedTimeouts.filter((ms) => ms === API_TIMEOUT_MS.READ).length >= 2,
    true,
  );

  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
    })) as typeof fetch;

  await assert.rejects(
    () => getProject(SAMPLE_PROJECT.id, { timeoutMs: 25 }),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.category, "timeout_error");
      assert.equal(err.endpoint, `/api/projects/${SAMPLE_PROJECT.id}`);
      return true;
    },
  );

  const controller = new AbortController();
  const pending = listProjectExplorations(SAMPLE_PROJECT.id, undefined, {
    signal: controller.signal,
  });
  controller.abort();

  await assert.rejects(
    () => pending,
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.category, "aborted");
      assert.equal(
        err.endpoint,
        `/api/projects/${SAMPLE_PROJECT.id}/explorations`,
      );
      return true;
    },
  );

  globalThis.fetch = (async () => {
    throw new TypeError("Failed to fetch");
  }) as typeof fetch;

  await assert.rejects(
    () => listProjects(),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.category, "network_error");
      assert.equal(err.status, null);
      return true;
    },
  );
});

test("project API functions surface HTTP 404, 422, and 503 responses as ApiError", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });

  globalThis.fetch = (async () =>
    createJsonResponse(
      404,
      { detail: `Project '${SAMPLE_PROJECT.id}' was not found.` },
      "Not Found",
    )) as typeof fetch;

  await assert.rejects(
    () => getProject(SAMPLE_PROJECT.id),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 404);
      assert.equal(err.category, "http_error");
      return true;
    },
  );

  globalThis.fetch = (async () =>
    createJsonResponse(
      422,
      {
        detail: [
          {
            loc: ["path", "project_id"],
            msg: "Input should be a valid UUID",
            type: "uuid_parsing",
          },
        ],
      },
      "Unprocessable Entity",
    )) as typeof fetch;

  await assert.rejects(
    () => listProjectExplorations("invalid-uuid"),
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
      { detail: "PostgreSQL database is not configured." },
      "Service Unavailable",
    )) as typeof fetch;

  await assert.rejects(
    () => listProjects(),
    (err: unknown) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 503);
      assert.equal(err.category, "http_error");
      return true;
    },
  );
});
