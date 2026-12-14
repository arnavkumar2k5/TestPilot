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

const { createDashboardSummaryRequestController } = await import(
  "@/lib/dashboard/requestController"
);

const SUMMARY: DashboardSummaryResponse = {
  total_projects: 1,
  total_explorations: 2,
  total_test_plans: 1,
  total_test_cases: 3,
  total_executions: 1,
  execution_runs_by_status: {
    passed: 1,
    failed: 0,
    blocked: 0,
    partial: 0,
    error: 0,
    other: 0,
  },
  test_case_outcomes: {
    passed: 3,
    failed: 0,
    blocked: 0,
    skipped: 0,
    error: 0,
    other: 0,
  },
  recent_explorations: [],
  recent_executions: [],
};

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (error: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function recordCallbacks(events: string[]) {
  return {
    onStart: () => events.push("loading"),
    onSuccess: () => events.push("success"),
    onError: () => events.push("error"),
  };
}

test("reports loading and error states, then retries successfully", async () => {
  let calls = 0;
  const events: string[] = [];
  const controller = createDashboardSummaryRequestController(async () => {
    calls += 1;
    if (calls === 1) {
      throw new Error("backend detail");
    }
    return SUMMARY;
  });
  const callbacks = recordCallbacks(events);

  await controller.load(callbacks);
  assert.deepEqual(events, ["loading", "error"]);

  await controller.load(callbacks);
  assert.deepEqual(events, ["loading", "error", "loading", "success"]);
  assert.equal(calls, 2);
  controller.dispose();
});

test("ignores stale responses when a newer dashboard request wins", async () => {
  const pending: Deferred<DashboardSummaryResponse>[] = [];
  const signals: AbortSignal[] = [];
  const controller = createDashboardSummaryRequestController(({ signal }) => {
    const request = deferred<DashboardSummaryResponse>();
    pending.push(request);
    signals.push(signal);
    return request.promise;
  });
  const firstEvents: string[] = [];
  const secondEvents: string[] = [];

  const firstRequest = controller.load(recordCallbacks(firstEvents));
  const secondRequest = controller.load(recordCallbacks(secondEvents));
  assert.equal(signals[0]?.aborted, true);

  pending[1]!.resolve(SUMMARY);
  await secondRequest;
  pending[0]!.resolve(SUMMARY);
  await firstRequest;

  assert.deepEqual(firstEvents, ["loading"]);
  assert.deepEqual(secondEvents, ["loading", "success"]);
  controller.dispose();
});

test("dispose aborts an in-flight request and prevents post-cleanup updates", async () => {
  const request = deferred<DashboardSummaryResponse>();
  let signal: AbortSignal | undefined;
  const events: string[] = [];
  const controller = createDashboardSummaryRequestController((options) => {
    signal = options.signal;
    return request.promise;
  });

  const pendingRequest = controller.load(recordCallbacks(events));
  controller.dispose();
  request.resolve(SUMMARY);
  await pendingRequest;

  assert.equal(signal?.aborted, true);
  assert.deepEqual(events, ["loading"]);
  await controller.load(recordCallbacks(events));
  assert.deepEqual(events, ["loading"]);
});
