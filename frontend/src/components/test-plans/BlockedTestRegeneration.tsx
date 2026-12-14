"use client";

import { useEffect, useRef, useState } from "react";

import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import { regenerateBlockedTests } from "@/lib/api";
import type {
  RegenerateBlockedTestsResponse,
  RegenerationMode,
  TestCase,
  TestPlan,
} from "@/lib/types/testpilot";
import {
  createRegenerationRequest,
  filterSelectableTestIds,
  formatRegenerationError,
  getDefaultSelectedTestIds,
  isAutomaticallyEligible,
  isOutcomeUnknownErrorCategory,
  MAX_REGENERATION_SELECTION,
  updateSelectedTestIds,
  type RegenerationError,
  type RegenerationLockCategory,
  type RegenerationTargeting,
} from "@/components/test-plans/regeneration";

interface BlockedTestRegenerationProps {
  testPlanId: string;
  explorationId: string | null;
  plan: TestPlan;
  onSuccess: (response: RegenerateBlockedTestsResponse) => void;
}

function TestIds({ ids }: { ids: string[] }) {
  return ids.length > 0 ? (
    <ul className="mt-1 flex flex-wrap gap-1.5">
      {ids.map((testId) => (
        <li key={testId}>
          <code className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-xs text-slate-700">
            {testId}
          </code>
        </li>
      ))}
    </ul>
  ) : (
    <p className="mt-1 text-sm text-slate-500">None</p>
  );
}

function RegenerationOutcome({
  response,
}: {
  response: RegenerateBlockedTestsResponse;
}) {
  const groups = [
    { label: "Targeted", ids: response.targeted_test_ids, variant: "info" as const },
    {
      label: "Regenerated",
      ids: response.regenerated_test_ids,
      variant: "success" as const,
    },
    {
      label: "Unchanged",
      ids: response.unchanged_test_ids,
      variant: "warning" as const,
    },
    {
      label: "Passed and preserved",
      ids: response.preserved_passed_test_ids,
      variant: "neutral" as const,
    },
  ];

  return (
    <Card role="status" aria-live="polite" className="border-emerald-200">
      <CardHeader>
        <div>
          <CardTitle>Regeneration completed</CardTitle>
          <CardDescription>
            The displayed plan reflects the latest response. A targeted case may
            remain unchanged, and zero cases may be targeted when none qualify.
          </CardDescription>
        </div>
        <Badge variant="success">Updated</Badge>
      </CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-2">
        {groups.map((group) => (
          <div
            key={group.label}
            className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-3"
          >
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-slate-800">
                {group.label}
              </span>
              <Badge variant={group.variant}>{group.ids.length}</Badge>
            </div>
            <TestIds ids={group.ids} />
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function ErrorNotice({ error }: { error: RegenerationError }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm font-semibold text-rose-900">{error.title}</p>
        {error.status !== null ? (
          <Badge variant="danger">HTTP {error.status}</Badge>
        ) : null}
      </div>
      <p className="mt-1 text-sm leading-5 text-rose-800">{error.message}</p>
    </div>
  );
}

export function BlockedTestRegeneration({
  testPlanId,
  explorationId,
  plan,
  onSuccess,
}: BlockedTestRegenerationProps) {
  const [targeting, setTargeting] = useState<RegenerationTargeting>("automatic");
  const [selectedIds, setSelectedIds] = useState<string[]>(() =>
    getDefaultSelectedTestIds(plan.test_cases),
  );
  const [mode, setMode] = useState<RegenerationMode>("evidence_only");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [selectionError, setSelectionError] = useState<string | null>(null);
  const [requestError, setRequestError] = useState<RegenerationError | null>(null);
  const [outcome, setOutcome] = useState<RegenerateBlockedTestsResponse | null>(
    null,
  );
  const [lockedErrorCategory, setLockedErrorCategory] =
    useState<RegenerationLockCategory | null>(null);
  const submitLockRef = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const selectableSelectedIds = filterSelectableTestIds(selectedIds, plan.test_cases);
  const automaticallyEligibleCount = plan.test_cases.filter(
    (testCase) =>
      testCase.verification_status !== "passed" &&
      isAutomaticallyEligible(testCase),
  ).length;
  const linkedExplorationId = explorationId?.trim() || null;
  const submissionLocked = lockedErrorCategory !== null;
  const canProceed =
    Boolean(linkedExplorationId) &&
    plan.test_cases.length > 0 &&
    !submitting &&
    !submissionLocked &&
    (targeting === "automatic" || selectableSelectedIds.length > 0);

  function handleTargetingChange(nextTargeting: RegenerationTargeting): void {
    setTargeting(nextTargeting);
    setConfirming(false);
    setSelectionError(null);
    setRequestError(null);
  }

  function handleSelectionChange(testCase: TestCase, checked: boolean): void {
    const update = updateSelectedTestIds(
      selectableSelectedIds,
      testCase,
      checked,
    );
    setSelectedIds(update.selectedIds);
    setSelectionError(
      update.error === "selection_limit"
        ? `Select no more than ${MAX_REGENERATION_SELECTION} test cases.`
        : update.error === "passed_protected"
          ? "Passed test cases cannot be selected."
          : null,
    );
    setRequestError(null);
    setOutcome(null);
  }

  async function handleConfirmRegeneration(): Promise<void> {
    if (!canProceed || !linkedExplorationId || submitLockRef.current) {
      return;
    }

    submitLockRef.current = true;
    setSubmitting(true);
    setRequestError(null);
    setOutcome(null);

    try {
      const request = createRegenerationRequest(testPlanId, linkedExplorationId, {
        targeting,
        selectedIds: selectableSelectedIds,
        mode,
      });
      const response = await regenerateBlockedTests(request);
      if (!mountedRef.current) {
        return;
      }
      onSuccess(response);
      setOutcome(response);
      setSelectedIds(getDefaultSelectedTestIds(response.test_plan.test_cases));
      setConfirming(false);
    } catch (error: unknown) {
      if (!mountedRef.current) {
        return;
      }
      const formattedError = formatRegenerationError(error, mode);
      setRequestError(formattedError);
      if (isOutcomeUnknownErrorCategory(formattedError.category)) {
        setLockedErrorCategory(formattedError.category);
      }
    } finally {
      submitLockRef.current = false;
      if (mountedRef.current) {
        setSubmitting(false);
      }
    }
  }

  return (
    <section aria-labelledby="blocked-test-regeneration-heading" className="space-y-4">
      <Card>
        <CardHeader className="flex-col gap-2 sm:flex-row">
          <div>
            <CardTitle>
              <span id="blocked-test-regeneration-heading">
                Regenerate test cases
              </span>
            </CardTitle>
            <CardDescription>
              Use backend automatic targeting or select up to{" "}
              {MAX_REGENERATION_SELECTION} non-passed cases manually. Passed
              cases remain protected.
            </CardDescription>
          </div>
          <Badge variant={targeting === "automatic" ? "info" : "neutral"}>
            {targeting === "automatic"
              ? "Automatic targeting"
              : `${selectableSelectedIds.length}/${MAX_REGENERATION_SELECTION} selected`}
          </Badge>
        </CardHeader>

        <CardContent className="space-y-5">
          {!linkedExplorationId ? (
            <div
              role="note"
              className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-5 text-amber-900"
            >
              This saved plan has no linked exploration, so its test cases
              cannot be regenerated.
            </div>
          ) : null}

          <fieldset
            disabled={submitting || !linkedExplorationId}
            className="space-y-2"
          >
            <legend className="mb-2 text-sm font-semibold text-slate-800">
              Target selection
            </legend>
            <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 px-3.5 py-3">
              <input
                type="radio"
                name="regeneration-targeting"
                value="automatic"
                checked={targeting === "automatic"}
                onChange={() => handleTargetingChange("automatic")}
                className="mt-1 h-4 w-4 border-slate-300 text-indigo-600 focus:ring-indigo-600"
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">
                  Automatic targeting
                  <span className="ml-2 text-xs font-normal text-indigo-700">
                    Recommended
                  </span>
                </span>
                <span className="mt-1 block text-xs leading-5 text-slate-600">
                  Omits explicit test IDs so the backend targets all blocked,
                  failed, execution-error, and manual-review-required cases
                  using both the saved plan and latest linked execution history.
                </span>
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 px-3.5 py-3">
              <input
                type="radio"
                name="regeneration-targeting"
                value="manual"
                checked={targeting === "manual"}
                onChange={() => handleTargetingChange("manual")}
                className="mt-1 h-4 w-4 border-slate-300 text-indigo-600 focus:ring-indigo-600"
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">
                  Manual selection
                </span>
                <span className="mt-1 block text-xs leading-5 text-slate-600">
                  Submit an explicit list of up to {MAX_REGENERATION_SELECTION}{" "}
                  non-passed test IDs. Preselection only reflects saved plan
                  statuses (execution error outcomes are resolved by the backend).
                </span>
              </span>
            </label>
          </fieldset>

          <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-3">
            <p className="text-sm font-medium text-slate-800">
              Snapshot-eligible cases visible here: {automaticallyEligibleCount}
            </p>
            <p className="mt-1 text-xs leading-5 text-slate-600">
              Saved plan snapshots show blocked, failed, and
              manual-review-required statuses. Execution error outcomes are
              resolved on the backend when automatic targeting is used.
            </p>
            {targeting === "manual" &&
            automaticallyEligibleCount > MAX_REGENERATION_SELECTION ? (
              <p className="mt-1 text-xs font-medium text-amber-800">
                The first {MAX_REGENERATION_SELECTION} snapshot-eligible cases
                are preselected; adjust the selection as needed.
              </p>
            ) : null}
          </div>

          {targeting === "manual" ? (
            <fieldset disabled={submitting || !linkedExplorationId}>
              <legend className="mb-2 text-sm font-semibold text-slate-800">
                Test cases
              </legend>
              <ul className="space-y-2">
                {plan.test_cases.map((testCase) => {
                  const passed = testCase.verification_status === "passed";
                  const eligible = isAutomaticallyEligible(testCase);
                  const checked = selectableSelectedIds.includes(testCase.test_id);

                  return (
                    <li
                      key={testCase.test_id}
                      className="rounded-lg border border-slate-200 px-3.5 py-3"
                    >
                      <label className="flex items-start gap-3">
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={passed || submitting || !linkedExplorationId}
                          onChange={(event) =>
                            handleSelectionChange(testCase, event.target.checked)
                          }
                          className="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-600 disabled:cursor-not-allowed"
                          aria-label={`Select ${testCase.test_id}: ${testCase.title}`}
                        />
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-2">
                            <span className="break-words text-sm font-medium text-slate-900">
                              {testCase.title}
                            </span>
                            <code className="font-mono text-xs text-slate-500">
                              {testCase.test_id}
                            </code>
                          </span>
                          <span className="mt-1 flex flex-wrap gap-1.5">
                            {passed ? (
                              <Badge variant="success">Passed — protected</Badge>
                            ) : eligible ? (
                              <Badge variant="warning">Snapshot-eligible</Badge>
                            ) : (
                              <Badge variant="neutral">Manual selection</Badge>
                            )}
                            {checked && !eligible && !passed ? (
                              <Badge variant="info">User-selected</Badge>
                            ) : null}
                            {testCase.manual_review_required ? (
                              <Badge variant="warning">Manual review required</Badge>
                            ) : null}
                          </span>
                          <span className="mt-1 block text-xs text-slate-600">
                            {testCase.verification_status.replaceAll("_", " ")}
                            {" · "}
                            {testCase.execution_readiness.replaceAll("_", " ")}
                          </span>
                        </span>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </fieldset>
          ) : null}

          {targeting === "manual" && selectionError ? (
            <p role="alert" className="text-sm text-rose-800">
              {selectionError}
            </p>
          ) : null}

          <fieldset
            disabled={submitting || !linkedExplorationId}
            className="space-y-2"
          >
            <legend className="mb-2 text-sm font-semibold text-slate-800">
              Regeneration mode
            </legend>
            <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 px-3.5 py-3">
              <input
                type="radio"
                name="regeneration-mode"
                value="evidence_only"
                checked={mode === "evidence_only"}
                onChange={() => setMode("evidence_only")}
                className="mt-1 h-4 w-4 border-slate-300 text-indigo-600 focus:ring-indigo-600"
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">
                  Evidence-only
                  <span className="ml-2 text-xs font-normal text-indigo-700">
                    Recommended
                  </span>
                </span>
                <span className="mt-1 block text-xs leading-5 text-slate-600">
                  Repair using existing exploration and execution evidence.
                </span>
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 px-3.5 py-3">
              <input
                type="radio"
                name="regeneration-mode"
                value="gemini_assisted"
                checked={mode === "gemini_assisted"}
                onChange={() => setMode("gemini_assisted")}
                className="mt-1 h-4 w-4 border-slate-300 text-indigo-600 focus:ring-indigo-600"
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">
                  Gemini-assisted
                </span>
                <span className="mt-1 block text-xs leading-5 text-slate-600">
                  Uses Gemini to assist with repair and may take longer.
                </span>
              </span>
            </label>
          </fieldset>

          {requestError ? <ErrorNotice error={requestError} /> : null}

          {lockedErrorCategory !== null ? (
            <p className="text-xs leading-5 text-amber-900">
              {lockedErrorCategory === "timeout_error"
                ? "This request timed out, so further submissions are disabled to avoid duplicate work. The request outcome is unknown and the server may still be processing it. Reload the saved plan before retrying."
                : "A network error interrupted this request, so further submissions are disabled to avoid duplicate work. The request outcome is unknown and the server may still have processed it. Reload the saved plan before retrying."}
            </p>
          ) : null}

          {!confirming ? (
            <Button
              type="button"
              onClick={() => {
                setRequestError(null);
                setOutcome(null);
                setConfirming(true);
              }}
              disabled={!canProceed}
            >
              Review regeneration
            </Button>
          ) : (
            <div className="space-y-3 rounded-lg border border-indigo-200 bg-indigo-50/70 p-4">
              <div>
                <h3 className="text-sm font-semibold text-indigo-950">
                  Confirm regeneration
                </h3>
                {targeting === "automatic" ? (
                  <p className="mt-1 text-xs leading-5 text-indigo-900">
                    This synchronously runs automatic backend targeting in{" "}
                    {mode === "evidence_only" ? "evidence-only" : "Gemini-assisted"}{" "}
                    mode. The backend determines the eligible target cases
                    (blocked, failed, execution-error, and
                    manual-review-required) from the saved plan and latest
                    linked execution history. Passed tests remain protected.
                  </p>
                ) : (
                  <>
                    <p className="mt-1 text-xs leading-5 text-indigo-900">
                      This synchronously submits {selectableSelectedIds.length}{" "}
                      selected test
                      {selectableSelectedIds.length === 1 ? " case" : " cases"} in{" "}
                      {mode === "evidence_only"
                        ? "evidence-only"
                        : "Gemini-assisted"}{" "}
                      mode. Passed tests remain protected. Some targeted cases
                      may remain unchanged.
                    </p>
                    <TestIds ids={selectableSelectedIds} />
                  </>
                )}
              </div>
              {submitting ? (
                <div
                  role="status"
                  aria-live="polite"
                  className="flex items-center gap-2 text-sm text-indigo-900"
                >
                  <span
                    aria-hidden="true"
                    className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-700"
                  />
                  Regeneration is running. This may take several minutes.
                </div>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  onClick={() => void handleConfirmRegeneration()}
                  disabled={!canProceed}
                >
                  Confirm and regenerate
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setConfirming(false)}
                  disabled={submitting}
                >
                  {targeting === "automatic" ? "Cancel" : "Change selection"}
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {outcome ? <RegenerationOutcome response={outcome} /> : null}
    </section>
  );
}
