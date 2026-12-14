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
  PROJECTS_PAGE_SIZE,
  buildListProjectsQuery,
  formatEntityCount,
  formatProjectDate,
  formatProjectListError,
  formatProjectName,
  formatProjectOrigin,
  getProjectPaginationState,
  isValidProjectId,
} = await import("@/components/projects/projectsList");
const { ApiError } = await import("@/lib/api/errors");

test("buildListProjectsQuery validates pagination parameters without clamping", () => {
  assert.equal(PROJECTS_PAGE_SIZE, 20);
  assert.deepEqual(buildListProjectsQuery(), { limit: 20, offset: 0 });
  assert.deepEqual(buildListProjectsQuery({ limit: 50, offset: 40 }), {
    limit: 50,
    offset: 40,
  });

  for (const invalidLimit of [0, -1, 101, 12.5, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.throws(() => buildListProjectsQuery({ limit: invalidLimit }), RangeError);
  }

  for (const invalidOffset of [-1, -20, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.throws(() => buildListProjectsQuery({ offset: invalidOffset }), RangeError);
  }
});

test("isValidProjectId accepts canonical UUIDs and rejects malformed strings", () => {
  assert.equal(isValidProjectId("22222222-2222-4222-8222-222222222222"), true);
  assert.equal(
    isValidProjectId("  22222222-2222-4222-8222-222222222222  "),
    true,
  );
  assert.equal(isValidProjectId("not-a-uuid"), false);
  assert.equal(isValidProjectId(""), false);
});

test("formatProjectListError maps error categories safely and hides raw backend details", () => {
  const err503 = formatProjectListError(
    new ApiError({
      message: "postgres://admin:secret_pw@db.internal:5432/testpilot",
      status: 503,
      category: "http_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(err503.status, 503);
  assert.match(err503.message, /PostgreSQL/i);
  assert.equal(err503.message.includes("secret_pw"), false);
  assert.equal(err503.message.includes("db.internal"), false);

  const err422 = formatProjectListError(
    new ApiError({
      message: "raw stack column project_id limit mismatch",
      status: 422,
      category: "validation_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(err422.status, 422);
  assert.equal(err422.category, "validation_error");
  assert.equal(err422.title, "Invalid project request");
  assert.equal(err422.message.includes("raw stack"), false);

  const errTimeout = formatProjectListError(
    new ApiError({
      message: "Timed out after 10s",
      status: null,
      category: "timeout_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(errTimeout.category, "timeout_error");
  assert.match(errTimeout.title, /timed out/i);

  const errNetwork = formatProjectListError(
    new ApiError({
      message: "ECONNREFUSED 127.0.0.1:8000",
      status: null,
      category: "network_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(errNetwork.category, "network_error");
  assert.equal(errNetwork.title, "Backend unavailable");
  assert.equal(errNetwork.message.includes("127.0.0.1"), false);

  const errParse = formatProjectListError(
    new ApiError({
      message: "SyntaxError: unexpected token in HTML response",
      status: 200,
      category: "parse_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(errParse.category, "parse_error");
  assert.equal(errParse.message.includes("SyntaxError"), false);

  const err500 = formatProjectListError(
    new ApiError({
      message: "Traceback SQLAlchemy secret=xyz",
      status: 500,
      category: "http_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(err500.status, 500);
  assert.equal(err500.message.includes("Traceback"), false);
  assert.equal(err500.message.includes("secret=xyz"), false);

  const err404 = formatProjectListError(
    new ApiError({
      message: "Internal missing row details",
      status: 404,
      category: "http_error",
      endpoint: "/api/projects",
    }),
  );
  assert.equal(err404.status, 404);
  assert.equal(err404.message.includes("Internal missing row"), false);

  const errRange = formatProjectListError(
    new RangeError("offset must be a non-negative integer."),
  );
  assert.equal(errRange.category, "client_validation");
  assert.equal(errRange.status, null);

  const errUnknown = formatProjectListError(
    new Error("Sensitive local path /app/.env"),
  );
  assert.equal(errUnknown.status, null);
  assert.equal(errUnknown.category, null);
  assert.equal(errUnknown.message.includes(".env"), false);
});

test("formatting helpers handle valid, missing, null, and invalid project metadata", () => {
  const formattedDate = formatProjectDate("2026-12-14T10:15:00Z");
  assert.notEqual(formattedDate, "Date unavailable");
  assert.ok(formattedDate.length > 0);
  assert.equal(formatProjectDate("bad-date"), "Date unavailable");
  assert.equal(formatProjectDate("   "), "Date unavailable");
  assert.equal(formatProjectDate(null), "Date unavailable");
  assert.equal(formatProjectDate(undefined), "Date unavailable");

  assert.equal(
    formatProjectOrigin({
      normalized_origin: " https://example.com ",
      base_url: "https://example.com/",
      hostname: "example.com",
    }),
    "https://example.com",
  );
  assert.equal(
    formatProjectOrigin({
      normalized_origin: " ",
      base_url: "https://fallback.example/",
      hostname: "fallback.example",
    }),
    "https://fallback.example/",
  );
  assert.equal(
    formatProjectOrigin({ hostname: "only-host.example" }),
    "only-host.example",
  );
  assert.equal(formatProjectOrigin(null), "Origin unavailable");
  assert.equal(formatProjectOrigin({}), "Origin unavailable");

  assert.equal(formatProjectName("  My Workspace ", "example.com"), "My Workspace");
  assert.equal(formatProjectName("  ", "example.com"), "example.com");
  assert.equal(formatProjectName(null, null), "Unnamed project");

  assert.equal(formatEntityCount(1, "exploration"), "1 exploration");
  assert.equal(formatEntityCount(0, "test plan"), "0 test plans");
  assert.equal(formatEntityCount(5, "execution"), "5 executions");
  assert.equal(formatEntityCount(-2, "exploration"), "0 explorations");
  assert.equal(formatEntityCount(null, "exploration"), "0 explorations");
});

test("getProjectPaginationState computes ranges and button states across boundaries", () => {
  assert.deepEqual(getProjectPaginationState(null, 0, true), {
    firstVisible: 0,
    lastVisible: 0,
    previousDisabled: true,
    nextDisabled: true,
    summaryText: "Loading projects...",
  });

  assert.deepEqual(
    getProjectPaginationState(
      { items: [], total: 0, offset: 0, has_more: false },
      0,
      false,
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: true,
      nextDisabled: true,
      summaryText: "0 saved projects",
    },
  );

  const twentyItems = Array.from({ length: 20 }, () => ({}) as never);
  assert.deepEqual(
    getProjectPaginationState(
      { items: twentyItems, total: 45, offset: 0, has_more: true },
      0,
      false,
    ),
    {
      firstVisible: 1,
      lastVisible: 20,
      previousDisabled: true,
      nextDisabled: false,
      summaryText: "Showing 1–20 of 45 saved projects",
    },
  );

  assert.deepEqual(
    getProjectPaginationState(
      { items: twentyItems, total: 45, offset: 20, has_more: true },
      20,
      false,
    ),
    {
      firstVisible: 21,
      lastVisible: 40,
      previousDisabled: false,
      nextDisabled: false,
      summaryText: "Showing 21–40 of 45 saved projects",
    },
  );

  const fiveItems = Array.from({ length: 5 }, () => ({}) as never);
  assert.deepEqual(
    getProjectPaginationState(
      { items: fiveItems, total: 45, offset: 40, has_more: false },
      40,
      false,
    ),
    {
      firstVisible: 41,
      lastVisible: 45,
      previousDisabled: false,
      nextDisabled: true,
      summaryText: "Showing 41–45 of 45 saved projects",
    },
  );

  assert.deepEqual(
    getProjectPaginationState(
      { items: [], total: 45, offset: 60, has_more: false },
      60,
      false,
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: false,
      nextDisabled: true,
      summaryText: "Showing 0 of 45 saved projects",
    },
  );
});
