"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";

import { ExplorationExecutionResults } from "@/components/exploration/ExplorationExecutionResults";
import { ExplorationTestCaseCard } from "@/components/exploration/ExplorationTestCaseCard";
import { shouldFetchExecutionEvidenceForScreenshots } from "@/components/exploration/executionEvidence";
import {
  MAX_SELECTED_TESTS,
  filterEligibleTestIds,
  getTestPlanExecutionCapability,
  isAbortError,
  isExecutableTestCase,
} from "@/components/exploration/workflowGeneration";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import { executeTests, getExecution, isApiError } from "@/lib/api";
import type {
  EvidenceMetadataItem,
  ExecutionSummary,
  TestExecutionRequest,
  TestPlan,
} from "@/lib/types/testpilot";

type ExecutionStatusState =
  | "idle"
  | "executing"
  | "success"
  | "error"
  | "cancelled";

interface ExecutionError {
  title: string;
  message: string;
  status: number | null;
}

interface PlanSelectionState {
  plan: TestPlan;
  ids: string[];
}

interface PlanExecutionState {
  plan: TestPlan;
  status: ExecutionStatusState;
  summary: ExecutionSummary | null;
  evidence: EvidenceMetadataItem[] | null;
  evidenceLoading: boolean;
  evidenceLookupFailed: boolean;
  error: ExecutionError | null;
  persistenceWarning: boolean;
  elapsedSeconds: number;
}

function createInitialExecutionState(plan: TestPlan): PlanExecutionState {
  return {
    plan,
    status: "idle",
    summary: null,
    evidence: null,
    evidenceLoading: false,
    evidenceLookupFailed: false,
    error: null,
    persistenceWarning: false,
    elapsedSeconds: 0,
  };
}

function formatElapsedTime(totalSeconds: number): string {
  if (totalSeconds < 60) {
    return `${totalSeconds}s`;
  }

  const minutes = Math.floor(totalSeconds / 60);
  const seconds = String(totalSeconds % 60).padStart(2, "0");
  return `${minutes}m ${seconds}s`;
}

function formatExecutionError(error: unknown): ExecutionError {
  if (isApiError(error)) {
    switch (error.category) {
      case "aborted":
        return {
          title: "Execution request cancelled",
          message:
            "Request cancelled in this browser. The backend operation may continue running.",
          status: error.status,
        };
      case "timeout_error":
        return {
          title: "Execution timed out",
          message:
            "The execution request timed out. The backend operation may still be running; the outcome is unknown.",
          status: error.status,
        };
      case "network_error":
        return {
          title: "Backend unavailable",
          message:
            "Could not reach the backend. Check your connection and try again.",
          status: error.status,
        };
      case "validation_error":
        return {
          title: "Execution request rejected",
          message:
            "The selected tests or exploration could not be accepted. Refresh the plan and try again.",
          status: error.status,
        };
      case "lock_timeout":
        return {
          title: "Execution could not be saved",
          message: "Saving the execution was busy. Try again later.",
          status: error.status,
        };
      case "write_failure":
      case "database_error":
      case "persistence_error":
        return {
          title: "Execution history could not be saved",
          message:
            "The execution may have completed, but its history could not be saved.",
          status: error.status,
        };
      case "parse_error":
        return {
          title: "Unexpected execution response",
          message:
            "The backend returned an unexpected response. Try again if the execution outcome is unclear.",
          status: error.status,
        };
      case "http_error":
        if (error.status === 404) {
          return {
            title: "Saved plan unavailable",
            message: "The saved exploration or test plan could not be found.",
            status: error.status,
          };
        }
        if (error.status === 429) {
          return {
            title: "Execution service busy",
            message: "The execution service is busy. Wait briefly and try again.",
            status: error.status,
          };
        }
        return {
          title: "Test execution failed",
          message:
            error.status !== null && error.status >= 500
              ? "The backend could not complete the execution. Try again later."
              : "The execution request failed. Check the selected tests and try again.",
          status: error.status,
        };
    }
  }

  if (isAbortError(error)) {
    return {
      title: "Execution request cancelled",
      message:
        "Request cancelled in this browser. The backend operation may continue running.",
      status: null,
    };
  }

  return {
    title: "Test execution failed",
    message:
      "An unexpected error occurred during test execution. Please try again.",
    status: null,
  };
}

export interface GeneratedTestPlanSectionProps {
  testPlan: TestPlan;
  fallbackExplorationId?: string | null;
  onUpgradeToExploration?: () => void;
  upgradeDisabled?: boolean;
  onExecutionRunningChange?: (running: boolean) => void;
  onDashboardRefresh?: () => void;
}

export function GeneratedTestPlanSection({
  testPlan,
  fallbackExplorationId = null,
  onUpgradeToExploration,
  upgradeDisabled = false,
  onExecutionRunningChange,
  onDashboardRefresh,
}: GeneratedTestPlanSectionProps) {
  const [selectionState, setSelectionState] = useState<PlanSelectionState>(
    () => ({
      plan: testPlan,
      ids: [],
    }),
  );
  const [executionState, setExecutionState] = useState<PlanExecutionState>(
    () => createInitialExecutionState(testPlan),
  );

  const mountedRef = useRef(true);
  const executionInFlightRef = useRef(false);
  const activeExecutionControllerRef = useRef<AbortController | null>(null);
  const activeEvidenceControllerRef = useRef<AbortController | null>(null);
  const executionRequestIdRef = useRef(0);
  const executionTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const executionStartedAtRef = useRef<number | null>(null);
  const onExecutionRunningChangeRef = useRef(onExecutionRunningChange);

  useEffect(() => {
    onExecutionRunningChangeRef.current = onExecutionRunningChange;
  }, [onExecutionRunningChange]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      executionRequestIdRef.current += 1;
      executionInFlightRef.current = false;
      activeExecutionControllerRef.current?.abort();
      activeExecutionControllerRef.current = null;
      activeEvidenceControllerRef.current?.abort();
      activeEvidenceControllerRef.current = null;
      executionStartedAtRef.current = null;
      if (executionTimerRef.current !== null) {
        clearInterval(executionTimerRef.current);
        executionTimerRef.current = null;
      }
      onExecutionRunningChangeRef.current?.(false);
    };
  }, [testPlan]);

  function stopExecutionTimer(): void {
    if (executionTimerRef.current !== null) {
      clearInterval(executionTimerRef.current);
      executionTimerRef.current = null;
    }
    executionStartedAtRef.current = null;
  }

  const activeSelectionIds =
    selectionState.plan === testPlan ? selectionState.ids : [];
  const currentExecutionState =
    executionState.plan === testPlan
      ? executionState
      : createInitialExecutionState(testPlan);

  const generatedTestCases = testPlan.test_cases ?? [];
  const selectedTestIds = filterEligibleTestIds(
    activeSelectionIds,
    generatedTestCases,
    MAX_SELECTED_TESTS,
  );
  const isExecuting = currentExecutionState.status === "executing";
  const selectionLimitReached = selectedTestIds.length >= MAX_SELECTED_TESTS;
  const executionCapability = getTestPlanExecutionCapability(
    testPlan,
    fallbackExplorationId,
  );

  function handleSelectionChange(testId: string, selected: boolean): void {
    if (isExecuting || executionInFlightRef.current) {
      return;
    }

    setSelectionState((current) => {
      const baseIds = current.plan === testPlan ? current.ids : [];
      if (!selected) {
        return {
          plan: testPlan,
          ids: baseIds.filter((selectedId) => selectedId !== testId),
        };
      }

      if (baseIds.includes(testId) || baseIds.length >= MAX_SELECTED_TESTS) {
        return { plan: testPlan, ids: baseIds };
      }

      const selectedCase = generatedTestCases.find(
        (testCase) => testCase.test_id === testId,
      );
      if (!selectedCase || !isExecutableTestCase(selectedCase)) {
        return { plan: testPlan, ids: baseIds };
      }

      return {
        plan: testPlan,
        ids: [...baseIds, testId],
      };
    });
  }

  function handleCancelExecution(): void {
    const controller = activeExecutionControllerRef.current;
    if (!controller || !executionInFlightRef.current) {
      return;
    }

    controller.abort();
    activeEvidenceControllerRef.current?.abort();
    activeEvidenceControllerRef.current = null;
    executionRequestIdRef.current += 1;
    activeExecutionControllerRef.current = null;
    executionInFlightRef.current = false;
    stopExecutionTimer();
    onExecutionRunningChangeRef.current?.(false);
    setExecutionState({
      plan: testPlan,
      status: "cancelled",
      summary: null,
      evidence: null,
      evidenceLoading: false,
      evidenceLookupFailed: false,
      error: null,
      persistenceWarning: false,
      elapsedSeconds: 0,
    });
  }

  async function handleExecuteSelected(
    event: FormEvent<HTMLButtonElement>,
  ): Promise<void> {
    event.preventDefault();
    if (executionInFlightRef.current || isExecuting) {
      return;
    }

    if (
      !executionCapability.canExecute ||
      !executionCapability.resolvedExplorationId
    ) {
      setExecutionState({
        plan: testPlan,
        status: "error",
        summary: null,
        evidence: null,
        evidenceLoading: false,
        evidenceLookupFailed: false,
        error: {
          title: executionCapability.title,
          message: executionCapability.description,
          status: null,
        },
        persistenceWarning: false,
        elapsedSeconds: 0,
      });
      return;
    }

    const eligibleSelectedIds = filterEligibleTestIds(
      selectedTestIds,
      generatedTestCases,
      MAX_SELECTED_TESTS,
    );
    if (eligibleSelectedIds.length === 0) {
      setExecutionState({
        plan: testPlan,
        status: "error",
        summary: null,
        evidence: null,
        evidenceLoading: false,
        evidenceLookupFailed: false,
        error: {
          title: "No eligible tests selected",
          message:
            "Select at least one deterministic test without manual-review requirements.",
          status: null,
        },
        persistenceWarning: false,
        elapsedSeconds: 0,
      });
      return;
    }

    const payload: TestExecutionRequest = {
      exploration_id: executionCapability.resolvedExplorationId,
      test_ids: eligibleSelectedIds,
    };
    const controller = new AbortController();
    activeEvidenceControllerRef.current?.abort();
    activeEvidenceControllerRef.current = null;
    const requestId = executionRequestIdRef.current + 1;
    executionRequestIdRef.current = requestId;
    activeExecutionControllerRef.current = controller;
    executionInFlightRef.current = true;
    executionStartedAtRef.current = Date.now();
    onExecutionRunningChangeRef.current?.(true);

    setExecutionState({
      plan: testPlan,
      status: "executing",
      summary: null,
      evidence: null,
      evidenceLoading: false,
      evidenceLookupFailed: false,
      error: null,
      persistenceWarning: false,
      elapsedSeconds: 0,
    });

    executionTimerRef.current = setInterval(() => {
      if (
        mountedRef.current &&
        executionRequestIdRef.current === requestId &&
        executionStartedAtRef.current !== null
      ) {
        const nextElapsed = Math.floor(
          (Date.now() - executionStartedAtRef.current) / 1000,
        );
        setExecutionState((prev) =>
          prev.plan === testPlan && prev.status === "executing"
            ? { ...prev, elapsedSeconds: nextElapsed }
            : prev,
        );
      }
    }, 1000);

    try {
      const summary = await executeTests(payload, {
        signal: controller.signal,
      });
      if (!mountedRef.current || executionRequestIdRef.current !== requestId) {
        return;
      }
      const needsEvidenceLookup = shouldFetchExecutionEvidenceForScreenshots(
        summary,
        { persisted: true },
      );
      setExecutionState({
        plan: testPlan,
        status: "success",
        summary,
        evidence: needsEvidenceLookup ? null : [],
        evidenceLoading: needsEvidenceLookup,
        evidenceLookupFailed: false,
        error: null,
        persistenceWarning: false,
        elapsedSeconds: 0,
      });
      void onDashboardRefresh?.();

      if (needsEvidenceLookup) {
        const evidenceController = new AbortController();
        activeEvidenceControllerRef.current = evidenceController;
        void getExecution(summary.execution_id, {
          signal: evidenceController.signal,
        })
          .then((detail) => {
            if (
              !mountedRef.current ||
              executionRequestIdRef.current !== requestId
            ) {
              return;
            }
            setExecutionState((prev) =>
              prev.plan === testPlan && prev.summary === summary
                ? {
                    ...prev,
                    evidence: detail.evidence,
                    evidenceLoading: false,
                    evidenceLookupFailed: false,
                  }
                : prev,
            );
          })
          .catch(() => {
            if (
              !mountedRef.current ||
              executionRequestIdRef.current !== requestId
            ) {
              return;
            }
            setExecutionState((prev) =>
              prev.plan === testPlan && prev.summary === summary
                ? {
                    ...prev,
                    evidence: null,
                    evidenceLoading: false,
                    evidenceLookupFailed: true,
                  }
                : prev,
            );
          })
          .finally(() => {
            if (activeEvidenceControllerRef.current === evidenceController) {
              activeEvidenceControllerRef.current = null;
            }
          });
      }
    } catch (error: unknown) {
      if (!mountedRef.current || executionRequestIdRef.current !== requestId) {
        return;
      }

      if (isApiError(error) && error.hasUnpersistedExecutionSummary) {
        setExecutionState({
          plan: testPlan,
          status: "error",
          summary: error.executionSummary,
          evidence: null,
          evidenceLoading: false,
          evidenceLookupFailed: false,
          error: null,
          persistenceWarning: true,
          elapsedSeconds: 0,
        });
      } else {
        setExecutionState({
          plan: testPlan,
          status: isAbortError(error) ? "cancelled" : "error",
          summary: null,
          evidence: null,
          evidenceLoading: false,
          evidenceLookupFailed: false,
          error: formatExecutionError(error),
          persistenceWarning: false,
          elapsedSeconds: 0,
        });
      }
    } finally {
      if (executionRequestIdRef.current === requestId) {
        activeExecutionControllerRef.current = null;
        executionInFlightRef.current = false;
        stopExecutionTimer();
        onExecutionRunningChangeRef.current?.(false);
      }
    }
  }

  return (
    <Card aria-labelledby="generated-plan-heading">
      <CardHeader className="flex-col gap-3 sm:flex-row sm:items-start">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle id="generated-plan-heading">
              Test Cases Generated
            </CardTitle>
            <Badge variant="warning">Proposed</Badge>
            <Badge variant={testPlan.inspection_performed ? "info" : "neutral"}>
              {testPlan.inspection_performed
                ? "Exploration-Grounded"
                : "URL-Only"}
            </Badge>
          </div>
          <CardDescription>
            {testPlan.inspection_performed
              ? "Generated cases have not been executed or verified."
              : "Proposed scenarios generated from URL and scope without live website inspection."}
          </CardDescription>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 sm:col-span-2 lg:col-span-1">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Website URL
            </dt>
            <dd className="mt-1 break-all font-mono text-xs text-slate-900">
              {testPlan.url}
            </dd>
          </div>
          <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Model
            </dt>
            <dd className="mt-1 break-words text-sm text-slate-900">
              {testPlan.model}
            </dd>
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Test cases
            </dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
              {generatedTestCases.length}
            </dd>
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Plan status
            </dt>
            <dd className="mt-1">
              <Badge variant="warning">{testPlan.status}</Badge>
            </dd>
          </div>
        </dl>

        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Summary
          </h3>
          <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
            {testPlan.summary}
          </p>
        </div>

        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900">
          {testPlan.disclaimer}
        </p>

        <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/60 px-3.5 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-semibold text-slate-900">
                Execute selected tests
              </p>
              <p className="mt-0.5 text-xs text-slate-500" aria-live="polite">
                {executionCapability.mode === "url_only_proposed"
                  ? "Playwright execution disabled for URL-only plans"
                  : `${selectedTestIds.length} of ${MAX_SELECTED_TESTS} tests selected`}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {executionCapability.showUpgradeAction && onUpgradeToExploration ? (
                <Button
                  type="button"
                  variant="primary"
                  size="md"
                  disabled={upgradeDisabled || isExecuting}
                  onClick={onUpgradeToExploration}
                >
                  Explore &amp; Generate Grounded Tests
                </Button>
              ) : null}
              <Button
                type="button"
                variant={
                  executionCapability.showUpgradeAction && onUpgradeToExploration
                    ? "outline"
                    : "primary"
                }
                size="md"
                disabled={
                  isExecuting ||
                  !executionCapability.canExecute ||
                  selectedTestIds.length === 0
                }
                aria-busy={isExecuting}
                onClick={(event) => void handleExecuteSelected(event)}
              >
                {isExecuting
                  ? "Executing Selected Tests..."
                  : "Execute Selected Tests"}
              </Button>
            </div>
          </div>

          {!executionCapability.canExecute ? (
            <div
              role="note"
              className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-5 text-amber-950"
            >
              <p className="font-semibold">{executionCapability.title}</p>
              <p className="mt-0.5 text-amber-900">
                {executionCapability.description}
              </p>
            </div>
          ) : null}

          {isExecuting ? (
            <div
              role="status"
              aria-live="polite"
              className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-indigo-200 bg-indigo-50 px-3 py-2.5"
            >
              <div className="flex items-start gap-2 text-xs leading-5 text-indigo-950">
                <span
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-indigo-300 border-t-indigo-600"
                  aria-hidden="true"
                />
                <div>
                  <p className="font-semibold">
                    Test execution is running. This may take several minutes.
                  </p>
                  <p className="mt-0.5 text-indigo-900/80">
                    Elapsed time:{" "}
                    {formatElapsedTime(currentExecutionState.elapsedSeconds)}
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleCancelExecution}
                aria-label="Cancel test execution request"
              >
                Cancel Execution
              </Button>
            </div>
          ) : null}

          {currentExecutionState.status === "cancelled" ? (
            <p
              role="status"
              className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-900"
            >
              Request cancelled in this browser. The backend operation may
              continue running.
            </p>
          ) : null}

          {currentExecutionState.status === "error" &&
          currentExecutionState.error ? (
            <div
              role="alert"
              className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs leading-5 text-rose-900"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold">
                  {currentExecutionState.error.title}
                </p>
                {currentExecutionState.error.status !== null ? (
                  <Badge variant="danger">
                    HTTP {currentExecutionState.error.status}
                  </Badge>
                ) : null}
              </div>
              <p className="mt-1 text-rose-800">
                {currentExecutionState.error.message}
              </p>
            </div>
          ) : null}
        </div>

        {currentExecutionState.summary ? (
          <ExplorationExecutionResults
            summary={currentExecutionState.summary}
            persistenceWarning={currentExecutionState.persistenceWarning}
            evidence={currentExecutionState.evidence}
            evidenceLoading={currentExecutionState.evidenceLoading}
            evidenceLookupFailed={currentExecutionState.evidenceLookupFailed}
          />
        ) : null}

        {generatedTestCases.length > 0 ? (
          <section
            aria-labelledby="generated-test-cases-heading"
            className="space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3
                id="generated-test-cases-heading"
                className="text-sm font-semibold text-slate-900"
              >
                Generated test cases
              </h3>
              {executionCapability.mode !== "url_only_proposed" ? (
                <p
                  className="text-xs font-medium text-slate-600"
                  aria-live="polite"
                >
                  {selectedTestIds.length} of {MAX_SELECTED_TESTS} tests selected
                </p>
              ) : null}
            </div>
            <p className="text-xs text-slate-500">
              {executionCapability.mode === "url_only_proposed"
                ? "URL-only scenarios are proposed drafts without inspected DOM selectors and cannot be selected for Playwright execution."
                : "Only execution candidates can be selected. The backend performs additional eligibility checks; selection does not guarantee execution."}
            </p>
            {selectionLimitReached ? (
              <p
                role="status"
                className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
              >
                Selection limit reached. Deselect a test to select another.
              </p>
            ) : null}
            {generatedTestCases.map((testCase) => (
              <ExplorationTestCaseCard
                key={testCase.test_id}
                testCase={testCase}
                selected={selectedTestIds.includes(testCase.test_id)}
                onSelectionChange={handleSelectionChange}
                selectionDisabled={
                  !executionCapability.canExecute ||
                  selectionLimitReached ||
                  isExecuting
                }
              />
            ))}
          </section>
        ) : (
          <p
            role="status"
            className="rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3 text-sm text-slate-600"
          >
            No test cases were returned for this plan.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
