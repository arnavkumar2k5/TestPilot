import assert from "node:assert/strict";
import * as nodeModule from "node:module";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

import type { TestCase } from "@/lib/types/testpilot";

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
  filterSavedPlanSelectedTestIds,
  getSelectableSavedPlanTestCases,
} = await import("@/components/test-plans/executionSelection");

function makeTestCase(
  testId: string,
  overrides: Partial<TestCase> = {},
): TestCase {
  return {
    test_id: testId,
    name: testId,
    title: `Test ${testId}`,
    description: "",
    page_url: null,
    category: "functional",
    priority: "medium",
    preconditions: [],
    steps: [],
    expected_result: "",
    locator_hints: [],
    execution_readiness: "deterministic_executable",
    manual_review_required: false,
    manual_review_reason: null,
    verification_status: "proposed",
    referenced_elements: [],
    verification_instructions: null,
    assumptions: [],
    ...overrides,
  };
}

test("saved-plan selection excludes blocked and manual-review cases", () => {
  const cases = [
    makeTestCase("eligible"),
    makeTestCase("blocked", { verification_status: "blocked" }),
    makeTestCase("manual", { manual_review_required: true }),
    makeTestCase("proposed", { execution_readiness: "proposed_only" }),
  ];

  assert.deepEqual(
    getSelectableSavedPlanTestCases(cases).map((testCase) => testCase.test_id),
    ["eligible"],
  );
  assert.deepEqual(
    filterSavedPlanSelectedTestIds(
      ["eligible", "blocked", "manual", "proposed", "unknown"],
      cases,
    ),
    ["eligible"],
  );
});
