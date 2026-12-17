import {
  filterEligibleTestIds,
  isExecutableTestCase,
  MAX_SELECTED_TESTS,
} from "@/components/exploration/workflowGeneration";
import type { TestCase } from "@/lib/types/testpilot";

export function isSelectableSavedPlanTestCase(testCase: TestCase): boolean {
  return (
    isExecutableTestCase(testCase) &&
    testCase.verification_status !== "blocked"
  );
}

export function getSelectableSavedPlanTestCases(
  testCases: readonly TestCase[],
): TestCase[] {
  return testCases.filter(isSelectableSavedPlanTestCase);
}

export function filterSavedPlanSelectedTestIds(
  selectedIds: readonly string[],
  testCases: readonly TestCase[],
): string[] {
  return filterEligibleTestIds(
    selectedIds,
    getSelectableSavedPlanTestCases(testCases),
    MAX_SELECTED_TESTS,
  );
}
