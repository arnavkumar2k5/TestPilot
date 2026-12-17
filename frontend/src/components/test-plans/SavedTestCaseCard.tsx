import { useId } from "react";

import { Badge, type BadgeVariant, Card, CardContent, CardHeader } from "@/components/ui";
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

function StringList({
  items,
  emptyMessage,
}: {
  items: string[];
  emptyMessage: string;
}) {
  return items.length > 0 ? (
    <ul className="list-disc space-y-1 pl-5 text-sm leading-5 text-slate-700">
      {items.map((item, index) => (
        <li key={`${index}-${item}`}>{item}</li>
      ))}
    </ul>
  ) : (
    <p className="text-sm text-slate-500">{emptyMessage}</p>
  );
}

function DetailField({
  label,
  value,
  className = "",
}: {
  label: string;
  value: string;
  className?: string;
}) {
  return (
    <div className={className}>
      <dt className="text-xs font-semibold text-slate-600">{label}</dt>
      <dd className="mt-1 whitespace-pre-wrap break-words text-sm leading-5 text-slate-800">
        {value}
      </dd>
    </div>
  );
}

interface SavedTestCaseCardProps {
  testCase: TestCase;
  selected?: boolean;
  selectionDisabled?: boolean;
  onSelectionChange?: (testId: string, selected: boolean) => void;
}

export function SavedTestCaseCard({
  testCase,
  selected = false,
  selectionDisabled = false,
  onSelectionChange,
}: SavedTestCaseCardProps) {
  const selectionId = useId();
  const isExecutionCandidate =
    testCase.execution_readiness === "deterministic_executable" &&
    testCase.manual_review_required === false &&
    testCase.verification_status !== "blocked";

  return (
    <Card>
      <CardHeader className="flex-col gap-3 sm:flex-row">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-[11px] font-medium text-slate-500">
            {testCase.test_id}
          </p>
          <h3 className="mt-1 break-words text-sm font-semibold tracking-tight text-slate-900">
            {testCase.title}
          </h3>
        </div>
        <div className="flex shrink-0 flex-col gap-2 sm:items-end">
          <div className="flex flex-wrap gap-2">
            <Badge variant="accent">{formatLabel(testCase.category)}</Badge>
            <Badge variant={getPriorityVariant(testCase.priority)}>
              {formatLabel(testCase.priority)}
            </Badge>
          </div>
          {onSelectionChange ? (
            <label
              htmlFor={selectionId}
              className={`flex items-center gap-2 text-xs font-medium ${
                !isExecutionCandidate || selectionDisabled
                  ? "cursor-not-allowed text-slate-400"
                  : "cursor-pointer text-slate-700"
              }`}
            >
              <input
                id={selectionId}
                type="checkbox"
                checked={selected}
                disabled={!isExecutionCandidate || selectionDisabled}
                onChange={(event) =>
                  onSelectionChange(testCase.test_id, event.target.checked)
                }
                aria-label={
                  isExecutionCandidate
                    ? `${selected ? "Deselect" : "Select"} ${testCase.test_id} for execution`
                    : `${testCase.test_id} is not selectable for execution`
                }
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 accent-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed"
              />
              <span>
                {isExecutionCandidate
                  ? selected
                    ? "Selected for execution"
                    : "Select for execution"
                  : "Not selectable for execution"}
              </span>
            </label>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <dl className="grid gap-3 sm:grid-cols-2">
          <DetailField label="Name" value={testCase.name || "Not provided"} />
          <DetailField label="Title" value={testCase.title} />
          <DetailField
            label="Page URL"
            value={testCase.page_url ?? "Not available"}
            className="sm:col-span-2"
          />
        </dl>

        <section aria-label="Description">
          <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
            Description
          </h4>
          <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
            {testCase.description}
          </p>
        </section>

        <section aria-label="Preconditions">
          <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
            Preconditions
          </h4>
          <StringList
            items={testCase.preconditions}
            emptyMessage="No preconditions provided."
          />
        </section>

        <section aria-label="Test steps">
          <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
            Steps
          </h4>
          <ol className="list-decimal space-y-1 pl-5 text-sm leading-5 text-slate-700">
            {testCase.steps.map((step, index) => (
              <li key={`${testCase.test_id}-step-${index}`}>{step}</li>
            ))}
          </ol>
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

        <dl className="grid gap-3 sm:grid-cols-2">
          <div>
            <dt className="text-xs font-semibold text-slate-600">
              Execution readiness
            </dt>
            <dd className="mt-1">
              <Badge variant={getReadinessVariant(testCase.execution_readiness)}>
                {formatLabel(testCase.execution_readiness)}
              </Badge>
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-slate-600">
              Verification status
            </dt>
            <dd className="mt-1">
              <Badge variant={getVerificationVariant(testCase.verification_status)}>
                {formatLabel(testCase.verification_status)}
              </Badge>
            </dd>
          </div>
          <DetailField
            label="Manual review required"
            value={testCase.manual_review_required ? "Yes" : "No"}
          />
          <DetailField
            label="Manual review reason"
            value={testCase.manual_review_reason ?? "Not provided"}
          />
        </dl>

        <details className="rounded-lg border border-slate-200 bg-slate-50/60">
          <summary className="cursor-pointer px-3.5 py-2.5 text-xs font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
            Technical details
          </summary>
          <div className="space-y-4 border-t border-slate-200 px-3.5 py-3">
            <section aria-label="Locator hints">
              <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                Locator hints
              </h4>
              <StringList
                items={testCase.locator_hints}
                emptyMessage="No locator hints provided."
              />
            </section>
            <section aria-label="Referenced elements">
              <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                Referenced elements
              </h4>
              <StringList
                items={testCase.referenced_elements}
                emptyMessage="No referenced elements provided."
              />
            </section>
            <DetailField
              label="Verification instructions"
              value={testCase.verification_instructions ?? "Not provided"}
            />
            <section aria-label="Assumptions">
              <h4 className="mb-1.5 text-xs font-semibold text-slate-700">
                Assumptions
              </h4>
              <StringList
                items={testCase.assumptions}
                emptyMessage="No assumptions provided."
              />
            </section>
          </div>
        </details>
      </CardContent>
    </Card>
  );
}
