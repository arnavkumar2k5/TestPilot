"use client";

import { FailureScreenshotPreview } from "@/components/exploration/FailureScreenshotPreview";
import { resolveTestScreenshotState } from "@/components/exploration/executionEvidence";
import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import type {
  EvidenceMetadataItem,
  ExecutionStatus,
  ExecutionSummary,
  StepStatus,
  TestExecutionResult,
  TestStepResult,
  VerificationStatus,
} from "@/lib/types/testpilot";

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function formatDuration(durationMs: number): string {
  if (!Number.isFinite(durationMs) || durationMs <= 0) {
    return "0ms";
  }
  if (durationMs < 1000) {
    return `${Math.round(durationMs)}ms`;
  }

  const totalSeconds = durationMs / 1000;
  if (totalSeconds < 60) {
    return `${totalSeconds >= 10 ? totalSeconds.toFixed(1) : totalSeconds.toFixed(2)}s`;
  }

  const roundedTotalSeconds = Math.round(totalSeconds);
  const minutes = Math.floor(roundedTotalSeconds / 60);
  const seconds = roundedTotalSeconds % 60;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

function getExecutionStatusVariant(status: ExecutionStatus): BadgeVariant {
  switch (status) {
    case "passed":
      return "success";
    case "failed":
      return "danger";
    case "blocked":
      return "warning";
    case "error":
      return "danger";
  }
}

function getVerificationStatusVariant(
  status: VerificationStatus,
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

function getStepStatusVariant(status: StepStatus): BadgeVariant {
  switch (status) {
    case "passed":
      return "success";
    case "failed":
      return "danger";
    case "blocked":
      return "warning";
    case "skipped":
      return "neutral";
    case "error":
      return "danger";
  }
}

function Metric({
  label,
  value,
  variant = "default",
}: {
  label: string;
  value: number | string;
  variant?: "default" | "passed" | "failed" | "blocked";
}) {
  const valueClass =
    variant === "passed"
      ? "text-emerald-700"
      : variant === "failed"
        ? "text-rose-700"
        : variant === "blocked"
          ? "text-amber-800"
          : "text-slate-900";

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className={`mt-1 text-lg font-semibold tabular-nums ${valueClass}`}>
        {value}
      </dd>
    </div>
  );
}

function StringList({
  items,
  emptyMessage,
}: {
  items: string[];
  emptyMessage: string;
}) {
  if (items.length === 0) {
    return <p className="text-xs text-slate-500">{emptyMessage}</p>;
  }

  return (
    <ul className="list-disc space-y-1 pl-5 text-sm leading-5 text-slate-700">
      {items.map((item, index) => (
        <li key={`${index}-${item}`}>{item}</li>
      ))}
    </ul>
  );
}

function TextDetail({
  label,
  value,
}: {
  label: string;
  value: string | null;
}) {
  return (
    <div>
      <h5 className="text-xs font-semibold text-slate-700">{label}</h5>
      <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-5 text-slate-700">
        {value?.trim() ? value : "Not returned"}
      </p>
    </div>
  );
}

function StepResult({ step }: { step: TestStepResult }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/50 px-3.5 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-semibold text-slate-800">
          Step {step.step_number}
        </p>
        <Badge variant={getStepStatusVariant(step.status)}>
          {formatLabel(step.status)}
        </Badge>
      </div>
      <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
        <div>
          <dt className="font-semibold text-slate-600">Instruction</dt>
          <dd className="mt-0.5 whitespace-pre-wrap break-words text-slate-700">
            {step.instruction}
          </dd>
        </div>
        <div>
          <dt className="font-semibold text-slate-600">Action</dt>
          <dd className="mt-0.5 text-slate-700">{formatLabel(step.action)}</dd>
        </div>
        {step.target?.trim() ? (
          <div className="sm:col-span-2">
            <dt className="font-semibold text-slate-600">Target</dt>
            <dd className="mt-0.5 break-all font-mono text-slate-700">
              {step.target}
            </dd>
          </div>
        ) : null}
        {step.expected?.trim() ? (
          <div>
            <dt className="font-semibold text-slate-600">Expected</dt>
            <dd className="mt-0.5 whitespace-pre-wrap break-words text-slate-700">
              {step.expected}
            </dd>
          </div>
        ) : null}
        {step.actual?.trim() ? (
          <div>
            <dt className="font-semibold text-slate-600">Actual</dt>
            <dd className="mt-0.5 whitespace-pre-wrap break-words text-slate-700">
              {step.actual}
            </dd>
          </div>
        ) : null}
        <div>
          <dt className="font-semibold text-slate-600">Duration</dt>
          <dd className="mt-0.5 tabular-nums text-slate-700">
            {formatDuration(step.duration_ms)}
          </dd>
        </div>
        {step.error?.trim() ? (
          <div className="sm:col-span-2">
            <dt className="font-semibold text-slate-600">Error</dt>
            <dd className="mt-0.5 whitespace-pre-wrap break-words text-rose-700">
              {step.error}
            </dd>
          </div>
        ) : null}
        {step.error_category ? (
          <div className="sm:col-span-2">
            <dt className="font-semibold text-slate-600">Error category</dt>
            <dd className="mt-0.5 text-slate-700">
              {formatLabel(step.error_category)}
            </dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}

function TestResult({
  executionId,
  result,
  persisted,
  evidence,
  evidenceLoading,
  evidenceLookupFailed,
}: {
  executionId: string;
  result: TestExecutionResult;
  persisted: boolean;
  evidence: EvidenceMetadataItem[] | null;
  evidenceLoading: boolean;
  evidenceLookupFailed: boolean;
}) {
  const executedAssertions = result.executed_assertions ?? [];
  const skippedAssertions = result.skipped_or_unsupported_assertions ?? [];
  const screenshotState = resolveTestScreenshotState({
    executionId,
    persisted,
    result,
    evidence,
    evidenceLoading,
    evidenceLookupFailed,
  });

  return (
    <Card>
      <CardHeader className="flex-col gap-3 sm:flex-row">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-[11px] font-medium text-slate-500">
            {result.test_id}
          </p>
          <h4 className="mt-1 break-words text-sm font-semibold text-slate-900">
            {result.title}
          </h4>
        </div>
        <div className="flex flex-wrap gap-2">
          <Badge variant={getExecutionStatusVariant(result.status)}>
            Execution: {formatLabel(result.status)}
          </Badge>
          <Badge variant={getVerificationStatusVariant(result.verification_status)}>
            Verification: {formatLabel(result.verification_status)}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className="font-semibold text-slate-600">Execution readiness</dt>
            <dd className="mt-1 text-slate-800">
              {formatLabel(result.execution_readiness)}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-600">Page URL</dt>
            <dd className="mt-1 break-all font-mono text-slate-800">
              {result.page_url?.trim() ? result.page_url : "Not returned"}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-600">Duration</dt>
            <dd className="mt-1 tabular-nums text-slate-800">
              {formatDuration(result.duration_ms)}
            </dd>
          </div>
        </dl>

        <div className="flex flex-wrap gap-2">
          <Badge variant={result.executed ? "success" : "neutral"}>
            Executed: {result.executed ? "Yes" : "No"}
          </Badge>
          <Badge variant={result.attempted ? "info" : "neutral"}>
            Attempted: {result.attempted ? "Yes" : "No"}
          </Badge>
          <Badge variant={result.completed ? "success" : "neutral"}>
            Completed: {result.completed ? "Yes" : "No"}
          </Badge>
        </div>

        <details className="rounded-lg border border-slate-200 bg-slate-50/50">
          <summary className="cursor-pointer px-3.5 py-2.5 text-xs font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
            Test steps ({result.step_results.length})
          </summary>
          <div className="space-y-2 border-t border-slate-200 px-3.5 py-3">
            {result.step_results.length > 0 ? (
              result.step_results.map((step) => (
                <StepResult
                  key={`${result.test_id}-step-${step.step_number}`}
                  step={step}
                />
              ))
            ) : (
              <p className="text-xs text-slate-500">
                No step-level results were returned.
              </p>
            )}
          </div>
        </details>

        <details className="rounded-lg border border-slate-200 bg-slate-50/50">
          <summary className="cursor-pointer px-3.5 py-2.5 text-xs font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
            Assertions and failure information
          </summary>
          <div className="space-y-4 border-t border-slate-200 px-3.5 py-3">
            <div>
              <h5 className="mb-1.5 text-xs font-semibold text-slate-700">
                Executed assertions
              </h5>
              <StringList
                items={executedAssertions}
                emptyMessage="No executed assertions were returned."
              />
            </div>
            <div>
              <h5 className="mb-1.5 text-xs font-semibold text-slate-700">
                Skipped or unsupported assertions
              </h5>
              <StringList
                items={skippedAssertions}
                emptyMessage="No skipped or unsupported assertions were returned."
              />
            </div>
            <TextDetail label="Expected summary" value={result.expected_summary} />
            <TextDetail label="Actual summary" value={result.actual_summary} />
            <TextDetail label="Error details" value={result.error_details} />
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <h5 className="text-xs font-semibold text-slate-700">
                  Failure origin
                </h5>
                <p className="mt-1 text-sm text-slate-700">
                  {formatLabel(result.failure_origin)}
                </p>
              </div>
              <div>
                <h5 className="text-xs font-semibold text-slate-700">
                  Failure classification
                </h5>
                <p className="mt-1 text-sm text-slate-700">
                  {formatLabel(result.failure_classification)}
                </p>
              </div>
            </div>
          </div>
        </details>

        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3">
          <h5 className="text-xs font-semibold text-slate-700">
            Failure screenshot
          </h5>
          {screenshotState.kind === "available" ? (
            <div className="mt-2.5 space-y-3">
              {screenshotState.items.map((shot, index) => (
                <FailureScreenshotPreview
                  key={shot.evidenceId}
                  src={shot.url}
                  alt={shot.alt}
                  caption={
                    screenshotState.items.length > 1
                      ? `Failure screenshot ${index + 1} of ${screenshotState.items.length}`
                      : `Failure screenshot for ${result.test_id}`
                  }
                  fileSizeBytes={shot.fileSizeBytes}
                />
              ))}
            </div>
          ) : screenshotState.kind === "capture_error" ? (
            <p className="mt-1 text-xs text-rose-700">
              Screenshot capture error: {screenshotState.message}
            </p>
          ) : screenshotState.kind === "loading" ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-1.5 flex items-center gap-2 text-xs text-slate-600"
            >
              <span
                className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
                aria-hidden="true"
              />
              Loading failure screenshot preview...
            </div>
          ) : screenshotState.kind === "unpersisted" ? (
            <p className="mt-1 text-xs text-amber-800">
              A failure screenshot was captured during this run, but browser
              preview is unavailable because execution history could not be
              saved.
            </p>
          ) : screenshotState.kind === "unavailable" ? (
            <p className="mt-1 text-xs text-slate-600">
              {screenshotState.reason === "lookup_failed"
                ? "A failure screenshot was recorded, but persisted screenshot evidence could not be loaded."
                : "A failure screenshot was recorded, but no persisted browser preview is available."}
            </p>
          ) : (
            <p className="mt-1 text-xs text-slate-500">
              No failure screenshot was captured for this test.
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

export interface ExplorationExecutionResultsProps {
  summary: ExecutionSummary;
  persistenceWarning?: boolean;
  evidence?: EvidenceMetadataItem[] | null;
  evidenceLoading?: boolean;
  evidenceLookupFailed?: boolean;
}

export function ExplorationExecutionResults({
  summary,
  persistenceWarning = false,
  evidence = null,
  evidenceLoading = false,
  evidenceLookupFailed = false,
}: ExplorationExecutionResultsProps) {
  const results = summary.results ?? [];
  const persisted = !persistenceWarning;

  return (
    <section aria-label="Execution results" className="space-y-4">
      <Card>
        {persistenceWarning ? (
          <div
            role="alert"
            className="rounded-t-xl border-b border-amber-200 bg-amber-50 px-5 py-3"
          >
            <p className="text-xs font-semibold text-amber-950">
              Execution completed, but history could not be saved.
            </p>
            <p className="mt-1 text-xs leading-5 text-amber-900">
              This summary shows the completed browser run for this page session.
              It is not confirmed as persisted execution history.
            </p>
          </div>
        ) : null}
        <CardHeader>
          <div>
            <CardTitle>Execution Results</CardTitle>
            <CardDescription>
              Playwright execution summary for the selected test cases.
            </CardDescription>
          </div>
          <Badge variant="neutral">
            {summary.results.length} {summary.results.length === 1 ? "test" : "tests"}
          </Badge>
        </CardHeader>
        <CardContent className="space-y-4">
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Metric label="Execution ID" value={summary.execution_id} />
            <Metric label="Exploration ID" value={summary.exploration_id} />
            <Metric label="Website URL" value={summary.url} />
            <Metric label="Total requested" value={summary.total_requested} />
            <Metric label="Attempted" value={summary.attempted_count} />
            <Metric label="Completed" value={summary.completed_count} />
            <Metric label="Executed" value={summary.executed_count} />
            <Metric
              label="Total duration"
              value={formatDuration(summary.total_duration_ms)}
            />
          </dl>

          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Metric
              label="Passed"
              value={summary.passed_count}
              variant="passed"
            />
            <Metric
              label="Failed"
              value={summary.failed_count}
              variant="failed"
            />
            <Metric
              label="Blocked"
              value={summary.blocked_count}
              variant="blocked"
            />
            <Metric
              label="Automation errors"
              value={summary.automation_error_count}
              variant="failed"
            />
          </dl>
          <p className="text-xs text-slate-500">
            Backend assertion-failure count: {summary.assertion_failure_count}.
            This count is derived from failed tests, not a separate list of assertion
            results.
          </p>
        </CardContent>
      </Card>

      {results.length > 0 ? (
        <section aria-label="Individual test execution results" className="space-y-3">
          {results.map((result) => (
            <TestResult
              key={result.test_id}
              executionId={summary.execution_id}
              result={result}
              persisted={persisted}
              evidence={evidence}
              evidenceLoading={evidenceLoading}
              evidenceLookupFailed={evidenceLookupFailed}
            />
          ))}
        </section>
      ) : (
        <Card>
          <CardContent>
            <p role="status" className="text-sm text-slate-600">
              No individual test results were returned.
            </p>
          </CardContent>
        </Card>
      )}
    </section>
  );
}
