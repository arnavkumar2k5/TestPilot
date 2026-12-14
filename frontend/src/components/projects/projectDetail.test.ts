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
  PROJECT_SECTION_PAGE_SIZE,
  buildFilteredListHref,
  buildProjectSectionPaginationQuery,
  formatProjectDetailError,
  formatProjectSectionError,
  getProjectSectionPaginationState,
} = await import("@/components/projects/projectDetail");
const { ApiError } = await import("@/lib/api/errors");

const VALID_PROJECT_UUID = "22222222-2222-4222-8222-222222222222";

test("formatProjectDetailError maps 404, 422, 503, timeout, network, server, RangeError, and unknown errors safely", () => {
  const err404 = formatProjectDetailError(
    new ApiError({
      message: "SQL row project id=999 secret=abc missing",
      status: 404,
      category: "http_error",
      endpoint: `/api/projects/${VALID_PROJECT_UUID}`,
    }),
  );
  assert.equal(err404.status, 404);
  assert.equal(err404.title, "Project not found");
  assert.equal(err404.message.includes("secret=abc"), false);

  const err422 = formatProjectDetailError(
    new ApiError({
      message: "Internal pydantic trace /app/main.py",
      status: 422,
      category: "validation_error",
      endpoint: "/api/projects/bad-id",
    }),
  );
  assert.equal(err422.status, 422);
  assert.equal(err422.title, "Invalid project ID");
  assert.equal(err422.message.includes("main.py"), false);

  const err503 = formatProjectDetailError(
    new ApiError({
      message: "postgres://user:pass@db.internal:5432 failed",
      status: 503,
      category: "http_error",
      endpoint: `/api/projects/${VALID_PROJECT_UUID}`,
    }),
  );
  assert.equal(err503.status, 503);
  assert.match(err503.message, /PostgreSQL/i);
  assert.equal(err503.message.includes("db.internal"), false);

  const errTimeout = formatProjectDetailError(
    new ApiError({
      message: "Timed out after 10s",
      status: null,
      category: "timeout_error",
      endpoint: `/api/projects/${VALID_PROJECT_UUID}`,
    }),
  );
  assert.equal(errTimeout.category, "timeout_error");

  const errNetwork = formatProjectDetailError(
    new ApiError({
      message: "ECONNREFUSED 127.0.0.1:8000",
      status: null,
      category: "network_error",
      endpoint: `/api/projects/${VALID_PROJECT_UUID}`,
    }),
  );
  assert.equal(errNetwork.category, "network_error");
  assert.equal(errNetwork.message.includes("127.0.0.1"), false);

  const err500 = formatProjectDetailError(
    new ApiError({
      message: "Traceback sqlalchemy token=xyz",
      status: 500,
      category: "http_error",
      endpoint: `/api/projects/${VALID_PROJECT_UUID}`,
    }),
  );
  assert.equal(err500.status, 500);
  assert.equal(err500.message.includes("token=xyz"), false);

  const errRange = formatProjectDetailError(
    new RangeError("raw internal detail"),
  );
  assert.equal(errRange.category, "client_validation");
  assert.equal(errRange.title, "Invalid project ID");
  assert.equal(errRange.message.includes("raw internal detail"), false);

  const errUnknown = formatProjectDetailError(new Error("/app/.env leaked"));
  assert.equal(errUnknown.status, null);
  assert.equal(errUnknown.message.includes(".env"), false);
});

test("formatProjectSectionError produces safe section-scoped messages without leaking backend internals", () => {
  for (const section of ["explorations", "test_plans", "executions"] as const) {
    const err503 = formatProjectSectionError(
      section,
      new ApiError({
        message: "secret_dsn=postgres://host",
        status: 503,
        category: "http_error",
        endpoint: "/api/section",
      }),
    );
    assert.equal(err503.status, 503);
    assert.equal(err503.message.includes("secret_dsn"), false);

    const errTimeout = formatProjectSectionError(
      section,
      new ApiError({
        message: "raw timeout internal info",
        status: null,
        category: "timeout_error",
        endpoint: "/api/section",
      }),
    );
    assert.equal(errTimeout.category, "timeout_error");
    assert.equal(errTimeout.message.includes("raw timeout internal info"), false);
  }
});

test("buildProjectSectionPaginationQuery validates UUID and pagination without clamping", () => {
  assert.equal(PROJECT_SECTION_PAGE_SIZE, 5);
  assert.deepEqual(
    buildProjectSectionPaginationQuery(` ${VALID_PROJECT_UUID} `),
    {
      projectId: VALID_PROJECT_UUID,
      limit: 5,
      offset: 0,
    },
  );
  assert.deepEqual(
    buildProjectSectionPaginationQuery(VALID_PROJECT_UUID, 10, 20),
    {
      projectId: VALID_PROJECT_UUID,
      limit: 20,
      offset: 10,
    },
  );

  assert.throws(
    () => buildProjectSectionPaginationQuery("not-a-uuid"),
    RangeError,
  );
  for (const badLimit of [0, -1, 101, 5.5, Number.NaN]) {
    assert.throws(
      () => buildProjectSectionPaginationQuery(VALID_PROJECT_UUID, 0, badLimit),
      RangeError,
    );
  }
  for (const badOffset of [-1, -5, 1.2, Number.NaN]) {
    assert.throws(
      () => buildProjectSectionPaginationQuery(VALID_PROJECT_UUID, badOffset, 5),
      RangeError,
    );
  }
});

test("buildFilteredListHref builds project-scoped filter links and rejects invalid UUIDs", () => {
  assert.equal(
    buildFilteredListHref("explorations", ` ${VALID_PROJECT_UUID} `),
    `/explorations?project_id=${VALID_PROJECT_UUID}`,
  );
  assert.equal(
    buildFilteredListHref("test_plans", VALID_PROJECT_UUID),
    `/test-plans?project_id=${VALID_PROJECT_UUID}`,
  );
  assert.equal(
    buildFilteredListHref("executions", VALID_PROJECT_UUID),
    `/executions?project_id=${VALID_PROJECT_UUID}`,
  );
  assert.throws(() => buildFilteredListHref("executions", "bad-uuid"), RangeError);
});

test("getProjectSectionPaginationState handles loading, empty, multi-page, and out-of-range states", () => {
  assert.deepEqual(
    getProjectSectionPaginationState(null, 0, true, "test_plans"),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: true,
      nextDisabled: true,
      summaryText: "Loading test plans...",
    },
  );

  assert.deepEqual(
    getProjectSectionPaginationState(
      { items: [], total: 0, offset: 0, has_more: false },
      0,
      false,
      "executions",
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: true,
      nextDisabled: true,
      summaryText: "0 executions",
    },
  );

  const fiveItems = Array.from({ length: 5 }, () => ({}));
  assert.deepEqual(
    getProjectSectionPaginationState(
      { items: fiveItems, total: 12, offset: 5, has_more: true },
      5,
      false,
      "explorations",
    ),
    {
      firstVisible: 6,
      lastVisible: 10,
      previousDisabled: false,
      nextDisabled: false,
      summaryText: "Showing 6–10 of 12 explorations",
    },
  );

  assert.deepEqual(
    getProjectSectionPaginationState(
      { items: [], total: 12, offset: 20, has_more: false },
      20,
      false,
      "executions",
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: false,
      nextDisabled: true,
      summaryText: "Showing 0 of 12 executions",
    },
  );
});
