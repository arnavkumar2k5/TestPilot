import { useId } from "react";

import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardHeader,
} from "@/components/ui/Card";
import type { TestCase } from "@/lib/types/testpilot";

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function getPriorityVariant(priority: TestCase["priority"]): BadgeVariant {
  switch (priority) {
    case "critical":
      return "danger";
    case "high":
      return "warning";
    case "medium":
      return "info";
    case "low":
      return "neutral";
  }
}

function getVerificationVariant(
  status: TestCase["verification_status"],
): BadgeVariant {
  switch (status) {
    case "passed":
      return "success";
    case "failed":
      return "danger";
    case "blocked":
      return "warning";
    case "proposed":
      return "neutral";
  }
}

function getReadinessVariant(
  readiness: TestCase["execution_readiness"],
): BadgeVariant {
  switch (readiness) {
    case "deterministic_executable":
      return "info";
    case "manual_setup_required":
    case "manual_review_required":
      return "warning";
    case "proposed_only":
      return "neutral";
  }
}

function StringList({ items }: { items: string[] }) {
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm leading-5 text-slate-700">
      {items.map((item, index) => (
        <li key={`${index}-${item}`}>{item}</li>
      ))}
    </ul>
  );
}

export interface ExplorationTestCaseCardProps {
  testCase: TestCase;
  selected: boolean;
  onSelectionChange: (testId: string, selected: boolean) => void;
  selectionDisabled?: boolean;
}

export function ExplorationTestCaseCard({
  testCase,
  selected,
  onSelectionChange,
  selectionDisabled = false,
}: ExplorationTestCaseCardProps) {
  const selectionId = useId();
  const title = testCase.title?.trim() ? testCase.title : testCase.name;
  const pageUrl = testCase.page_url?.trim()
    ? testCase.page_url
    : "Not specified";
  const preconditions = testCase.preconditions ?? [];
  const steps = testCase.steps ?? [];
  const locatorHints = testCase.locator_hints ?? [];
  const referencedElements = testCase.referenced_elements ?? [];
  const assumptions = testCase.assumptions ?? [];
  const verificationInstructions = testCase.verification_instructions?.trim();
  const manualReviewReason = testCase.manual_review_reason?.trim();
  const isExecutionCandidate =
    testCase.execution_readiness === "deterministic_executable" &&
    testCase.manual_review_required === false;
  const isSelectionDisabled =
    !isExecutionCandidate || (selectionDisabled && !selected);
  const hasTechnicalDetails =
    locatorHints.length > 0 ||
    referencedElements.length > 0 ||
    Boolean(verificationInstructions) ||
    assumptions.length > 0;

  return (
    <Card>
      <CardHeader className="flex-col gap-3 sm:flex-row">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-[11px] font-medium text-slate-500">
            {testCase.test_id}
          </p>
          <h3 className="mt-1 break-words text-sm font-semibold tracking-tight text-slate-900">
            {title}
          </h3>
        </div>
        <div className="flex w-full shrink-0 flex-col gap-2 sm:w-auto sm:items-end">
          <div className="flex flex-wrap gap-2">
            <Badge variant="accent">{formatLabel(testCase.category)}</Badge>
            <Badge variant={getPriorityVariant(testCase.priority)}>
              {formatLabel(testCase.priority)}
            </Badge>
          </div>
          <label
            htmlFor={selectionId}
            className={`flex items-center gap-2 text-xs font-medium ${
              isSelectionDisabled
                ? "cursor-not-allowed text-slate-400"
                : "cursor-pointer text-slate-700"
            }`}
          >
            <input
              id={selectionId}
              type="checkbox"
              checked={selected}
              disabled={isSelectionDisabled}
              onChange={(event) =>
                onSelectionChange(testCase.test_id, event.target.checked)
              }
              aria-label={
                isExecutionCandidate
                  ? `${selected ? "Deselect" : "Select"} ${testCase.test_id} for future execution`
                  : `${testCase.test_id} is not selectable for execution`
              }
              className="h-4 w-4 rounded border-slate-300 text-indigo-600 accent-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed"
            />
            <span>
              {isExecutionCandidate
                ? selected
                  ? "Selected for future execution"
                  : "Select for future execution"
                : "Not selectable for execution"}
            </span>
          </label>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <div className="space-y-2">
          <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
            {testCase.description}
          </p>
          <p className="break-all text-xs leading-5 text-slate-600">
            <span className="font-semibold text-slate-700">Page URL: </span>
            <span className="font-mono">{pageUrl}</span>
          </p>
        </div>

        {preconditions.length > 0 ? (
          <section aria-label="Preconditions">
            <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
              Preconditions
            </h4>
            <StringList items={preconditions} />
          </section>
        ) : null}

        <section aria-label="Test steps">
          <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
            Test steps
          </h4>
          {steps.length > 0 ? (
            <ol className="list-decimal space-y-1 pl-5 text-sm leading-5 text-slate-700">
              {steps.map((step, index) => (
                <li key={`${testCase.test_id}-step-${index}`}>{step}</li>
              ))}
            </ol>
          ) : (
            <p className="text-sm text-slate-500">No steps were returned.</p>
          )}
        </section>

        <section
          aria-label="Expected result"
          className="rounded-lg border border-indigo-200 bg-indigo-50/70 px-3.5 py-3"
        >
          <h4 className="text-xs font-semibold uppercase tracking-wide text-indigo-900">
            Expected result
          </h4>
          <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-5 text-indigo-950">
            {testCase.expected_result}
          </p>
        </section>

        <section aria-label="Test status" className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <Badge
              variant={isExecutionCandidate ? "success" : "danger"}
              aria-label={
                isExecutionCandidate
                  ? "Execution candidate"
                  : "Not eligible for execution"
              }
            >
              {isExecutionCandidate
                ? "Execution candidate"
                : "Not eligible for execution"}
            </Badge>
            <Badge variant={getReadinessVariant(testCase.execution_readiness)}>
              Readiness: {formatLabel(testCase.execution_readiness)}
            </Badge>
            <Badge variant={getVerificationVariant(testCase.verification_status)}>
              Verification: {formatLabel(testCase.verification_status)}
            </Badge>
            {testCase.manual_review_required ? (
              <Badge variant="warning">Manual review required</Badge>
            ) : null}
          </div>
          <p className="text-xs text-slate-500">
            A candidate is not guaranteed to execute. The backend confirms final
            eligibility during execution, including inspected-page membership, page
            URL safety, DNS resolution, and step safety. Readiness is not a test result.
          </p>
          {manualReviewReason ? (
            <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-900">
              <span className="font-semibold">Manual review reason: </span>
              {manualReviewReason}
            </p>
          ) : null}
        </section>

        {hasTechnicalDetails ? (
          <details className="rounded-lg border border-slate-200 bg-slate-50/60">
            <summary className="cursor-pointer px-3.5 py-2.5 text-xs font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
              Technical details
            </summary>
            <div className="space-y-3 border-t border-slate-200 px-3.5 py-3">
              {locatorHints.length > 0 ? (
                <section aria-label="Locator hints">
                  <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                    Locator hints
                  </h4>
                  <StringList items={locatorHints} />
                </section>
              ) : null}
              {referencedElements.length > 0 ? (
                <section aria-label="Referenced elements">
                  <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                    Referenced elements
                  </h4>
                  <StringList items={referencedElements} />
                </section>
              ) : null}
              {verificationInstructions ? (
                <section aria-label="Verification instructions">
                  <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                    Verification instructions
                  </h4>
                  <p className="whitespace-pre-wrap break-words text-sm leading-5 text-slate-700">
                    {verificationInstructions}
                  </p>
                </section>
              ) : null}
              {assumptions.length > 0 ? (
                <section aria-label="Assumptions">
                  <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                    Assumptions
                  </h4>
                  <StringList items={assumptions} />
                </section>
              ) : null}
            </div>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}
