"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { MAX_SELECTED_TESTS } from "@/components/exploration/workflowGeneration";
import { BlockedTestRegeneration } from "@/components/test-plans/BlockedTestRegeneration";
import {
  filterSavedPlanSelectedTestIds,
  getSelectableSavedPlanTestCases,
  isSelectableSavedPlanTestCase,
} from "@/components/test-plans/executionSelection";
import { SavedTestCaseCard } from "@/components/test-plans/SavedTestCaseCard";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui";
import { executeTests, isApiError, listExecutions } from "@/lib/api";
import type {
  ExecutionHistoryItem,
  ExecutionSummary,
  RegenerateBlockedTestsResponse,
  TestExecutionRequest,
  TestPlanDetail,
} from "@/lib/types/testpilot";

interface SavedTestPlanDetailProps {
  detail: TestPlanDetail;
  refreshingMetadata?: boolean;
  metadataRefreshError?: string | null;
  onRetryMetadataRefresh?: () => void;
  onRegenerationSuccess: (response: RegenerateBlockedTestsResponse) => void;
  onExecutionCompleted: () => void;
}

interface ExecutionError {
  title: string;
  message: string;
  status: number | null;
}

interface ExecutionState {
  status: "idle" | "running" | "success" | "error";
  summary: ExecutionSummary | null;
  error: ExecutionError | null;
  persistenceWarning: boolean;
}

type HistoryState =
  | { status: "loading" }
  | { status: "success"; items: ExecutionHistoryItem[] }
  | { status: "error"; message: string };

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function formatDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Date unavailable";
  }

  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function formatExecutionError(error: unknown): ExecutionError {
  if (isApiError(error)) {
    if (error.category === "timeout_error") {
      return {
        title: "Execution timed out",
        message:
          "The request timed out. The backend operation may still be running, so its outcome is unknown.",
        status: error.status,
      };
    }
    if (error.category === "network_error") {
      return {
        title: "Backend unavailable",
        message: "Could not reach the backend. Check your connection and try again.",
        status: error.status,
      };
    }
    if (error.status === 404) {
      return {
        title: "Saved plan unavailable",
        message: "The saved exploration or test plan could not be found.",
        status: error.status,
      };
    }
    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Execution request rejected",
        message:
          "The selected tests or saved exploration could not be accepted. Refresh the plan and try again.",
        status: error.status,
      };
    }
    if (error.status === 429) {
      return {
        title: "Execution service busy",
        message: "Wait briefly and try again.",
        status: error.status,
      };
    }
    if (error.status === 503) {
      return {
        title: "Execution service unavailable",
        message:
          "The backend database or execution service is unavailable. Try again later.",
        status: error.status,
      };
    }
    if (error.status !== null && error.status >= 500) {
      return {
        title: "Test execution failed",
        message: "The backend could not complete the execution. Try again later.",
        status: error.status,
      };
    }
  }

  return {
    title: "Test execution failed",
    message: "An unexpected error occurred during execution. Please try again.",
    status: null,
  };
}

function formatHistoryDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Date unavailable";
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function getStatusVariant(
  status: string | null,
): "neutral" | "accent" | "success" | "warning" | "danger" | "info" {
  switch (status?.toLowerCase()) {
    case "completed":
    case "passed":
      return "success";
    case "partial":
      return "warning";
    case "failed":
    case "error":
      return "danger";
    case "proposed":
      return "accent";
    case "running":
      return "info";
    default:
      return "neutral";
  }
}

function MetadataField({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className="mt-1 break-words text-sm text-slate-900">{value}</dd>
    </div>
  );
}

export function SavedTestPlanDetail({
  detail,
  refreshingMetadata = false,
  metadataRefreshError = null,
  onRetryMetadataRefresh,
  onRegenerationSuccess,
  onExecutionCompleted,
}: SavedTestPlanDetailProps) {
  const plan = detail.test_plan;
  const explorationId = detail.exploration_id ?? plan.exploration_id;
  const explorationStatus = detail.exploration_status ?? plan.exploration_status;
  const selectableTestCases = getSelectableSavedPlanTestCases(plan.test_cases);
  const eligibleCount = selectableTestCases.length;
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [executionState, setExecutionState] = useState<ExecutionState>({
    status: "idle",
    summary: null,
    error: null,
    persistenceWarning: false,
  });
  const [historyState, setHistoryState] = useState<HistoryState>({
    status: "loading",
  });
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0);
  const executionInFlightRef = useRef(false);
  const activeExecutionControllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const historyRequestIdRef = useRef(0);
  const activeHistoryControllerRef = useRef<AbortController | null>(null);
  const selectedTestIds = filterSavedPlanSelectedTestIds(
    selectedIds,
    plan.test_cases,
  );
  const selectionLimitReached = selectedTestIds.length >= MAX_SELECTED_TESTS;
  const isExecuting = executionState.status === "running";

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      activeExecutionControllerRef.current?.abort();
      activeExecutionControllerRef.current = null;
      activeHistoryControllerRef.current?.abort();
      activeHistoryControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!explorationId) {
      return;
    }

    const controller = new AbortController();
    const requestId = historyRequestIdRef.current + 1;
    historyRequestIdRef.current = requestId;
    activeHistoryControllerRef.current?.abort();
    activeHistoryControllerRef.current = controller;

    void listExecutions(
      { exploration_id: explorationId, limit: 5, offset: 0 },
      { signal: controller.signal },
    )
      .then((response) => {
        if (
          !mountedRef.current ||
          historyRequestIdRef.current !== requestId
        ) {
          return;
        }
        setHistoryState({ status: "success", items: response.items });
      })
      .catch(() => {
        if (
          !mountedRef.current ||
          historyRequestIdRef.current !== requestId ||
          controller.signal.aborted
        ) {
          return;
        }
        setHistoryState({
          status: "error",
          message:
            "Execution history could not be loaded. The execution workflow remains available.",
        });
      })
      .finally(() => {
        if (
          mountedRef.current &&
          historyRequestIdRef.current === requestId &&
          activeHistoryControllerRef.current === controller
        ) {
          activeHistoryControllerRef.current = null;
        }
      });

    return () => {
      controller.abort();
      if (activeHistoryControllerRef.current === controller) {
        activeHistoryControllerRef.current = null;
      }
    };
  }, [explorationId, historyRefreshKey]);

  function handleSelectionChange(testId: string, selected: boolean): void {
    if (isExecuting || executionInFlightRef.current) {
      return;
    }
    setSelectedIds((current) => {
      if (!selected) {
        return current.filter((id) => id !== testId);
      }
      const currentEligible = filterSavedPlanSelectedTestIds(
        current,
        plan.test_cases,
      );
      if (
        currentEligible.includes(testId) ||
        currentEligible.length >= MAX_SELECTED_TESTS
      ) {
        return currentEligible;
      }
      const testCase = plan.test_cases.find((item) => item.test_id === testId);
      return testCase && isSelectableSavedPlanTestCase(testCase)
        ? [...currentEligible, testId]
        : currentEligible;
    });
  }

  async function handleRunSelectedTests(): Promise<void> {
    if (executionInFlightRef.current || !explorationId) {
      return;
    }
    const eligibleTestIds = filterSavedPlanSelectedTestIds(
      selectedTestIds,
      plan.test_cases,
    );
    if (eligibleTestIds.length === 0) {
      setExecutionState({
        status: "error",
        summary: null,
        error: {
          title: "No eligible tests selected",
          message:
            "Select at least one deterministic executable test without manual-review requirements.",
          status: null,
        },
        persistenceWarning: false,
      });
      return;
    }

    const payload: TestExecutionRequest = {
      exploration_id: explorationId,
      test_ids: eligibleTestIds,
    };
    const controller = new AbortController();
    activeExecutionControllerRef.current = controller;
    executionInFlightRef.current = true;
    setExecutionState({
      status: "running",
      summary: null,
      error: null,
      persistenceWarning: false,
    });

    try {
      const summary = await executeTests(payload, {
        signal: controller.signal,
      });
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      setExecutionState({
        status: "success",
        summary,
        error: null,
        persistenceWarning: false,
      });
      setHistoryState({ status: "loading" });
      setHistoryRefreshKey((current) => current + 1);
      onExecutionCompleted();
    } catch (error: unknown) {
      if (!mountedRef.current || controller.signal.aborted) {
        return;
      }
      if (isApiError(error) && error.hasUnpersistedExecutionSummary) {
        setExecutionState({
          status: "error",
          summary: error.executionSummary,
          error: formatExecutionError(error),
          persistenceWarning: true,
        });
      } else {
        setExecutionState({
          status: "error",
          summary: null,
          error: formatExecutionError(error),
          persistenceWarning: false,
        });
      }
    } finally {
      if (activeExecutionControllerRef.current === controller) {
        activeExecutionControllerRef.current = null;
        executionInFlightRef.current = false;
        if (mountedRef.current && !controller.signal.aborted) {
          setExecutionState((current) =>
            current.status === "running"
              ? { ...current, status: "idle" }
              : current,
          );
        }
      }
    }
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row">
          <div className="min-w-0">
            <CardTitle className="break-all font-mono text-base">
              {plan.url}
            </CardTitle>
            <CardDescription>Saved test plan</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant={getStatusVariant(detail.status)} dot>
              Plan: {formatLabel(detail.status)}
            </Badge>
            <Badge variant={plan.inspection_performed ? "success" : "neutral"}>
              Inspection: {plan.inspection_performed ? "Performed" : "Not performed"}
            </Badge>
            {explorationStatus ? (
              <Badge variant={getStatusVariant(explorationStatus)}>
                Exploration: {formatLabel(explorationStatus)}
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {refreshingMetadata ? (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3.5 py-2 text-xs text-indigo-900"
            >
              <span
                aria-hidden="true"
                className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-700"
              />
              Refreshing saved plan metadata...
            </div>
          ) : null}

          {metadataRefreshError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900"
            >
              <span>{metadataRefreshError}</span>
              {onRetryMetadataRefresh ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onRetryMetadataRefresh}
                >
                  Refresh metadata
                </Button>
              ) : null}
            </div>
          ) : null}

          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <MetadataField label="URL" value={detail.url} />
            <MetadataField label="Scope" value={plan.scope} />
            <MetadataField label="Model" value={plan.model} />
            <MetadataField
              label="Test cases"
              value={String(plan.test_cases.length)}
            />
            <MetadataField label="Created" value={formatDate(detail.created_at)} />
            <MetadataField label="Updated" value={formatDate(detail.updated_at)} />
            <MetadataField
              label="Exploration ID"
              value={explorationId ?? "No exploration linked"}
            />
            {explorationStatus ? (
              <MetadataField
                label="Exploration status"
                value={formatLabel(explorationStatus)}
              />
            ) : null}
          </dl>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Plan summary</CardTitle>
            <CardDescription>Summary returned with the saved test plan.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
            {plan.summary}
          </p>
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-amber-950">
              Disclaimer
            </h3>
            <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-5 text-amber-900">
              {plan.disclaimer}
            </p>
          </div>
        </CardContent>
      </Card>

      <section aria-labelledby="saved-test-cases-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2
            id="saved-test-cases-heading"
            className="text-sm font-semibold text-slate-900"
          >
            Test cases
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="neutral">{plan.test_cases.length}</Badge>
            <Badge variant={eligibleCount > 0 ? "info" : "warning"}>
              {eligibleCount} eligible
            </Badge>
          </div>
        </div>
        <Card>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Run deterministic tests
                </h3>
                <p className="mt-1 text-xs text-slate-600" aria-live="polite">
                  {selectedTestIds.length} of {MAX_SELECTED_TESTS} selected
                </p>
              </div>
              <Button
                type="button"
                variant="primary"
                size="md"
                disabled={
                  isExecuting ||
                  !explorationId ||
                  selectedTestIds.length === 0
                }
                aria-busy={isExecuting}
                onClick={() => void handleRunSelectedTests()}
              >
                {isExecuting ? "Running Selected Tests..." : "Run Selected Tests"}
              </Button>
            </div>
            {!explorationId ? (
              <p
                role="note"
                className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-950"
              >
                This saved plan has no linked exploration, so execution is unavailable.
              </p>
            ) : eligibleCount === 0 ? (
              <p
                role="note"
                className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-950"
              >
                There are no deterministic executable tests without manual-review requirements.
              </p>
            ) : (
              <p className="text-xs leading-5 text-slate-600">
                Only deterministic executable cases without manual-review requirements can be selected. A maximum of {MAX_SELECTED_TESTS} tests can be run at once.
              </p>
            )}
            {selectionLimitReached ? (
              <p role="status" className="text-xs text-amber-800">
                Selection limit reached. Deselect a test to select another.
              </p>
            ) : null}
            {isExecuting ? (
              <div
                role="status"
                aria-live="polite"
                className="flex items-center gap-2 rounded-md border border-indigo-200 bg-indigo-50 px-3 py-2.5 text-xs text-indigo-950"
              >
                <span
                  aria-hidden="true"
                  className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-indigo-300 border-t-indigo-700"
                />
                Playwright is running the selected tests. This may take several minutes.
              </div>
            ) : null}
            {executionState.status === "error" && executionState.error ? (
              <div
                role="alert"
                className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs leading-5 text-rose-900"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <p className="font-semibold">{executionState.error.title}</p>
                  {executionState.error.status !== null ? (
                    <Badge variant="danger">
                      HTTP {executionState.error.status}
                    </Badge>
                  ) : null}
                </div>
                <p className="mt-1 text-rose-800">
                  {executionState.error.message}
                </p>
              </div>
            ) : null}
            {executionState.status === "success" && executionState.summary ? (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs text-emerald-950"
              >
                <p>
                  Execution finished: {executionState.summary.passed_count} passed,{" "}
                  {executionState.summary.failed_count} failed,{" "}
                  {executionState.summary.blocked_count} blocked.
                </p>
                <Link
                  href={`/executions/${encodeURIComponent(executionState.summary.execution_id)}`}
                  className="font-semibold text-indigo-700 underline underline-offset-2 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  View execution detail
                </Link>
              </div>
            ) : null}
          </CardContent>
        </Card>
        {plan.test_cases.length > 0 ? (
          <>
            <p className="text-xs text-slate-500">
              Manual-review-required, blocked, and other non-deterministic cases remain visible but cannot be selected.
            </p>
            {plan.test_cases.map((testCase) => (
              <SavedTestCaseCard
                key={testCase.test_id}
                testCase={testCase}
                selected={selectedTestIds.includes(testCase.test_id)}
                selectionDisabled={
                  isExecuting ||
                  !explorationId ||
                  (!selectedTestIds.includes(testCase.test_id) &&
                    selectionLimitReached)
                }
                onSelectionChange={handleSelectionChange}
              />
            ))}
          </>
        ) : (
          <Card>
            <CardContent>
              <p role="status" className="text-sm text-slate-600">
                No test cases were returned for this plan.
              </p>
            </CardContent>
          </Card>
        )}
      </section>

      {explorationId ? (
        <section aria-labelledby="saved-plan-execution-history" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2
              id="saved-plan-execution-history"
              className="text-sm font-semibold text-slate-900"
            >
              Recent execution history
            </h2>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={historyState.status === "loading"}
              onClick={() => {
                setHistoryState({ status: "loading" });
                setHistoryRefreshKey((current) => current + 1);
              }}
            >
              Refresh history
            </Button>
          </div>
          {historyState.status === "loading" ? (
            <Card>
              <CardContent>
                <p role="status" aria-live="polite" className="text-sm text-slate-600">
                  Loading execution history...
                </p>
              </CardContent>
            </Card>
          ) : historyState.status === "error" ? (
            <Card>
              <CardContent>
                <p role="alert" className="text-sm text-amber-900">
                  {historyState.message}
                </p>
              </CardContent>
            </Card>
          ) : historyState.items.length > 0 ? (
            <Card>
              <CardContent className="divide-y divide-slate-200 py-0">
                {historyState.items.map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-3 py-3"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-slate-900">
                        {formatLabel(item.status)} · {item.passed_count} passed,{" "}
                        {item.failed_count} failed
                      </p>
                      <p className="mt-1 text-xs text-slate-500">
                        {formatHistoryDate(item.created_at)} · {item.total_requested} tests
                      </p>
                    </div>
                    <Link
                      href={`/executions/${encodeURIComponent(item.execution_id)}`}
                      className="text-xs font-semibold text-indigo-700 underline underline-offset-2 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                    >
                      View details
                    </Link>
                  </div>
                ))}
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent>
                <p role="status" className="text-sm text-slate-600">
                  No executions are recorded for this exploration yet.
                </p>
              </CardContent>
            </Card>
          )}
        </section>
      ) : null}

      <BlockedTestRegeneration
        testPlanId={detail.id}
        explorationId={explorationId}
        plan={plan}
        onSuccess={onRegenerationSuccess}
      />
    </div>
  );
}
