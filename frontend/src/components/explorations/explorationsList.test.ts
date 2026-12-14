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
  EXPLORATION_STATUS_FILTER_OPTIONS,
  EXPLORATIONS_PAGE_SIZE,
  buildListExplorationsQuery,
  formatExplorationDate,
  formatExplorationDuration,
  formatExplorationListError,
  getExplorationPaginationState,
  getExplorationStatusBadge,
  isValidUuid,
  parseExplorationStatusFilter,
} = await import("@/components/explorations/explorationsList");
const { ApiError } = await import("@/lib/api/errors");

test("EXPLORATION_STATUS_FILTER_OPTIONS defines All, Completed, Partial, and Failed", () => {
  assert.deepEqual(EXPLORATION_STATUS_FILTER_OPTIONS, [
    { value: "all", label: "All" },
    { value: "completed", label: "Completed" },
    { value: "partial", label: "Partial" },
    { value: "failed", label: "Failed" },
  ]);
  assert.equal(EXPLORATIONS_PAGE_SIZE, 20);
  assert.equal(parseExplorationStatusFilter(undefined), "all");
  assert.equal(parseExplorationStatusFilter(" PARTIAL "), "partial");
  assert.equal(parseExplorationStatusFilter("unknown"), "all");
});

test("buildListExplorationsQuery builds defaults, omits 'all' status, and handles missing filters", () => {
  assert.deepEqual(buildListExplorationsQuery(), {
    limit: 20,
    offset: 0,
  });

  assert.deepEqual(
    buildListExplorationsQuery({
      projectId: "   ",
      status: "all",
    }),
    {
      limit: 20,
      offset: 0,
    },
  );

  assert.deepEqual(
    buildListExplorationsQuery({
      projectId: " 11111111-1111-4111-8111-111111111111 ",
      status: " Completed ",
      limit: 50,
      offset: 40,
    }),
    {
      project_id: "11111111-1111-4111-8111-111111111111",
      status: "completed",
      limit: 50,
      offset: 40,
    },
  );
});

test("buildListExplorationsQuery validates project_id UUID and rejects invalid pagination without clamping", () => {
  assert.equal(isValidUuid("11111111-1111-4111-8111-111111111111"), true);
  assert.equal(isValidUuid("not-a-uuid"), false);

  assert.throws(
    () => buildListExplorationsQuery({ projectId: "not-a-uuid" }),
    (err: unknown) => err instanceof RangeError && /valid UUID/i.test(err.message),
  );

  for (const invalidLimit of [0, -1, 101, 20.5, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.throws(
      () => buildListExplorationsQuery({ limit: invalidLimit }),
      RangeError,
    );
  }

  for (const invalidOffset of [-1, -20, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.throws(
      () => buildListExplorationsQuery({ offset: invalidOffset }),
      RangeError,
    );
  }
});

test("formatExplorationListError maps 503, 422, timeout, network, server, client validation, and unknown errors", () => {
  const err503 = formatExplorationListError(
    new ApiError({
      message: "Database unavailable",
      status: 503,
      category: "http_error",
      endpoint: "/api/explorations",
    }),
  );
  assert.equal(err503.status, 503);
  assert.match(err503.message, /PostgreSQL/i);

  const err422 = formatExplorationListError(
    new ApiError({
      message: "project_id: Input should be a valid UUID",
      status: 422,
      category: "validation_error",
      endpoint: "/api/explorations",
    }),
  );
  assert.equal(err422.status, 422);
  assert.equal(err422.category, "validation_error");
  assert.equal(err422.title, "Invalid exploration filter");
  assert.equal(
    err422.message,
    "The exploration filter or pagination parameters are invalid. Review the query parameters and try again.",
  );

  const errTimeout = formatExplorationListError(
    new ApiError({
      message: "Timed out",
      status: null,
      category: "timeout_error",
      endpoint: "/api/explorations",
    }),
  );
  assert.equal(errTimeout.category, "timeout_error");
  assert.match(errTimeout.title, /timed out/i);

  const errNetwork = formatExplorationListError(
    new ApiError({
      message: "Network failure",
      status: null,
      category: "network_error",
      endpoint: "/api/explorations",
    }),
  );
  assert.equal(errNetwork.category, "network_error");
  assert.equal(errNetwork.title, "Backend unavailable");

  const err500 = formatExplorationListError(
    new ApiError({
      message: "Internal Server Error",
      status: 500,
      category: "http_error",
      endpoint: "/api/explorations",
    }),
  );
  assert.equal(err500.status, 500);
  assert.equal(err500.title, "Saved explorations unavailable");

  const errClient = formatExplorationListError(new RangeError("project_id filter must be a valid UUID."));
  assert.equal(errClient.category, "client_validation");
  assert.equal(errClient.status, null);

  const errUnknown = formatExplorationListError("unexpected string error");
  assert.equal(errUnknown.status, null);
  assert.equal(errUnknown.title, "Saved explorations unavailable");
});

test("formatExplorationListError hides raw backend details on HTTP 422 and validation_error", () => {
  const sensitiveDetail =
    "Internal traceback: table exploration_records column project_id mismatch for token=secret-123";
  const formatted = formatExplorationListError(
    new ApiError({
      message: sensitiveDetail,
      status: 422,
      category: "validation_error",
      endpoint: "/api/explorations",
      rawDetail: { trace: sensitiveDetail },
    }),
  );

  assert.equal(formatted.title, "Invalid exploration filter");
  assert.equal(
    formatted.message,
    "The exploration filter or pagination parameters are invalid. Review the query parameters and try again.",
  );
  assert.equal(formatted.status, 422);
  assert.equal(formatted.category, "validation_error");
  assert.equal(formatted.message.includes("Internal traceback"), false);
  assert.equal(formatted.message.includes("exploration_records"), false);
  assert.equal(formatted.message.includes("secret-123"), false);
});

test("formatExplorationDuration handles null, invalid, sub-minute, and minute/second values", () => {
  assert.equal(formatExplorationDuration(null), "—");
  assert.equal(formatExplorationDuration(undefined), "—");
  assert.equal(formatExplorationDuration(Number.NaN), "—");
  assert.equal(formatExplorationDuration(Number.POSITIVE_INFINITY), "—");
  assert.equal(formatExplorationDuration(-3), "—");

  assert.equal(formatExplorationDuration(0), "0s");
  assert.equal(formatExplorationDuration(0.45), "0.45s");
  assert.equal(formatExplorationDuration(12.5), "12.5s");
  assert.equal(formatExplorationDuration(59.96), "1m 00s");
  assert.equal(formatExplorationDuration(60), "1m 00s");
  assert.equal(formatExplorationDuration(125), "2m 05s");
});

test("formatExplorationDate formats valid timestamps and falls back safely for invalid dates", () => {
  const valid = formatExplorationDate("2026-12-14T10:15:00Z");
  assert.notEqual(valid, "Date unavailable");
  assert.ok(valid.length > 0);

  assert.equal(formatExplorationDate("not-a-date"), "Date unavailable");
  assert.equal(formatExplorationDate(""), "Date unavailable");
  assert.equal(formatExplorationDate("   "), "Date unavailable");
  assert.equal(formatExplorationDate(null), "Date unavailable");
  assert.equal(formatExplorationDate(undefined), "Date unavailable");
});

test("getExplorationStatusBadge maps completed, partial, failed, and unknown statuses", () => {
  assert.deepEqual(getExplorationStatusBadge("completed"), {
    variant: "success",
    label: "Completed",
  });
  assert.deepEqual(getExplorationStatusBadge(" partial "), {
    variant: "warning",
    label: "Partial",
  });
  assert.deepEqual(getExplorationStatusBadge("FAILED"), {
    variant: "danger",
    label: "Failed",
  });
  assert.deepEqual(getExplorationStatusBadge("timed_out"), {
    variant: "neutral",
    label: "Timed Out",
  });
  assert.deepEqual(getExplorationStatusBadge(null), {
    variant: "neutral",
    label: "Unknown",
  });
});

test("getExplorationPaginationState calculates ranges and disabled flags across boundaries", () => {
  assert.deepEqual(getExplorationPaginationState(null, 0, true), {
    firstVisible: 0,
    lastVisible: 0,
    previousDisabled: true,
    nextDisabled: true,
    summaryText: "Loading saved explorations...",
  });

  assert.deepEqual(
    getExplorationPaginationState(
      { items: [], total: 0, offset: 0, has_more: false },
      0,
      false,
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: true,
      nextDisabled: true,
      summaryText: "0 saved explorations",
    },
  );

  const twentyItems = Array.from({ length: 20 }, () => ({}) as never);
  assert.deepEqual(
    getExplorationPaginationState(
      { items: twentyItems, total: 45, offset: 0, has_more: true },
      0,
      false,
    ),
    {
      firstVisible: 1,
      lastVisible: 20,
      previousDisabled: true,
      nextDisabled: false,
      summaryText: "Showing 1–20 of 45 saved explorations",
    },
  );

  assert.deepEqual(
    getExplorationPaginationState(
      { items: twentyItems, total: 45, offset: 20, has_more: true },
      20,
      false,
    ),
    {
      firstVisible: 21,
      lastVisible: 40,
      previousDisabled: false,
      nextDisabled: false,
      summaryText: "Showing 21–40 of 45 saved explorations",
    },
  );

  assert.deepEqual(
    getExplorationPaginationState(
      { items: twentyItems, total: 45, offset: 20, has_more: true },
      20,
      true,
    ),
    {
      firstVisible: 21,
      lastVisible: 40,
      previousDisabled: true,
      nextDisabled: true,
      summaryText: "Loading saved explorations...",
    },
  );

  const fiveItems = Array.from({ length: 5 }, () => ({}) as never);
  assert.deepEqual(
    getExplorationPaginationState(
      { items: fiveItems, total: 45, offset: 40, has_more: false },
      40,
      false,
    ),
    {
      firstVisible: 41,
      lastVisible: 45,
      previousDisabled: false,
      nextDisabled: true,
      summaryText: "Showing 41–45 of 45 saved explorations",
    },
  );

  assert.deepEqual(
    getExplorationPaginationState(
      { items: [], total: 45, offset: 60, has_more: false },
      60,
      false,
    ),
    {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled: false,
      nextDisabled: true,
      summaryText: "Showing 0 of 45 saved explorations",
    },
  );
});
