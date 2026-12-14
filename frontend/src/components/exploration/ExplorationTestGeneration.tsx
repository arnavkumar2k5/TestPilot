"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { GeneratedTestPlanSection } from "@/components/exploration/GeneratedTestPlanSection";
import {
  evaluateGenerationGuard,
  formatOptionalMetadataText,
  requiresOverwriteConfirmation,
  type LinkedTestPlanStatus,
} from "@/components/explorations/explorationDetail";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import {
  generateTestsFromExploration,
  isApiError,
  type ApiErrorCategory,
} from "@/lib/api";
import type {
  GenerateFromExplorationRequest,
  TestPlan,
  TestPlanSummaryItem,
  WebsiteExploration,
} from "@/lib/types/testpilot";
import { MAX_SCOPE_LENGTH, normalizeScopeInput } from "@/lib/validation/url";

type GenerationState = "idle" | "generating" | "success" | "error";

export type ExplorationExistingPlanStatus =
  | "unknown"
  | "loading"
  | "none"
  | "exists"
  | "error";

interface GenerationError {
  title: string;
  message: string;
  status: number | null;
  canRefreshPlanStatus?: boolean;
}

function getHttpErrorMessage(status: number | null): string {
  switch (status) {
    case 404:
      return "The saved exploration could not be found.";
    case 409:
      return "The saved test plan changed concurrently while generation was running. Refresh linked-plan status and review the latest plan before retrying.";
    case 422:
      return "The saved exploration or testing scope was not accepted. Check the scope and try again.";
    case 429:
      return "The generation service is busy. Wait briefly and try again.";
    case 502:
    case 503:
      return "The generation service is temporarily unavailable. Try again later.";
    case 504:
      return "Test generation timed out. The backend operation may still be running; refresh linked-plan status before retrying.";
    default:
      return status !== null && status >= 500
        ? "The backend could not complete test generation. Try again later."
        : "Test generation failed. Check the saved exploration and try again.";
  }
}

function formatGenerationError(error: unknown): GenerationError {
  if (isApiError(error)) {
    const messages: Record<ApiErrorCategory, string> = {
      validation_error: getHttpErrorMessage(error.status),
      timeout_error:
        "Test generation timed out. The backend may still have completed and saved the plan; refresh linked-plan status before retrying.",
      network_error:
        "Could not reach the backend. The backend may still have completed test generation; check your connection and refresh linked-plan status before retrying.",
      aborted:
        "The request was cancelled in this browser. Cancellation does not guarantee server-side rollback; refresh linked-plan status before retrying.",
      parse_error:
        "The backend returned an unexpected response. Try again, and contact support if this continues.",
      http_error: getHttpErrorMessage(error.status),
      lock_timeout:
        "The generated plan could not be saved because the service was busy. Try again later.",
      write_failure:
        "The generated plan could not be saved. Try again later.",
      database_error:
        "The generated plan could not be saved because of a service issue. Try again later.",
      persistence_error:
        "The generated plan could not be saved because of a service issue. Try again later.",
    };

    const isConflict = error.status === 409;
    const isUnknownOutcome =
      error.category === "timeout_error" ||
      error.category === "network_error" ||
      error.category === "aborted" ||
      error.status === 504;

    return {
      title:
        error.category === "aborted"
          ? "Generation request cancelled"
          : error.category === "timeout_error"
            ? "Generation request timed out"
            : error.category === "network_error"
              ? "Backend unavailable"
              : isConflict
                ? "Saved test plan changed concurrently"
                : error.category === "validation_error"
                  ? "Generation request rejected"
                  : "Test generation failed",
      message: messages[error.category],
      status: error.status,
      canRefreshPlanStatus: isConflict || isUnknownOutcome,
    };
  }

  if (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    error.name === "AbortError"
  ) {
    return {
      title: "Generation request cancelled",
      message:
        "The request was cancelled in this browser. Cancellation does not guarantee server-side rollback; refresh linked-plan status before retrying.",
      status: null,
      canRefreshPlanStatus: true,
    };
  }

  return {
    title: "Test generation failed",
    message:
      "An unexpected error occurred during test generation. Please try again.",
    status: null,
  };
}

function mapExistingPlanStatus(
  status: ExplorationExistingPlanStatus | undefined,
): LinkedTestPlanStatus | "unknown" {
  switch (status) {
    case undefined:
      // Live exploration flow omits existingPlanStatus and does not require linked-plan lookup.
      return "known_none";
    case "loading":
      return "loading";
    case "none":
      return "known_none";
    case "exists":
      return "known_exists";
    case "error":
      return "lookup_error";
    case "unknown":
    default:
      return "unknown";
  }
}

export interface ExplorationTestGenerationProps {
  exploration: WebsiteExploration;
  defaultScopeHint?: string;
  existingPlanStatus?: ExplorationExistingPlanStatus;
  existingPlan?: TestPlanSummaryItem | null;
  onExistingPlanRefresh?: () => void;
  onPlanGenerated?: (testPlan: TestPlan) => void;
  onExecutionRunningChange?: (running: boolean) => void;
  onDashboardRefresh?: () => void;
}

export function ExplorationTestGeneration({
  exploration,
  defaultScopeHint,
  existingPlanStatus,
  existingPlan = null,
  onExistingPlanRefresh,
  onPlanGenerated,
  onExecutionRunningChange,
  onDashboardRefresh,
}: ExplorationTestGenerationProps) {
  const scopeInputId = useId();
  const scopeHintId = useId();
  const scopeErrorId = useId();
  const overwriteConfirmId = useId();
  const [scopeInput, setScopeInput] = useState("");
  const [scopeError, setScopeError] = useState<string | null>(null);
  const [generationState, setGenerationState] =
    useState<GenerationState>("idle");
  const [generationError, setGenerationError] =
    useState<GenerationError | null>(null);
  const [testPlan, setTestPlan] = useState<TestPlan | null>(null);
  const [isExecuting, setIsExecuting] = useState(false);

  const overwriteConfirmationKey = `${exploration.exploration_id ?? ""}\u0000${existingPlanStatus ?? ""}\u0000${existingPlan?.id ?? ""}\u0000${existingPlan?.updated_at ?? ""}`;
  const [overwriteConfirmation, setOverwriteConfirmation] = useState<{
    key: string;
    confirmed: boolean;
  }>({
    key: overwriteConfirmationKey,
    confirmed: false,
  });

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  const activeControllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);
  const previousExplorationIdRef = useRef(exploration.exploration_id);
  const onExecutionRunningChangeRef = useRef(onExecutionRunningChange);

  useEffect(() => {
    onExecutionRunningChangeRef.current = onExecutionRunningChange;
  }, [onExecutionRunningChange]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      inFlightRef.current = false;
      onExecutionRunningChangeRef.current?.(false);
    };
  }, []);

  useEffect(() => {
    if (previousExplorationIdRef.current === exploration.exploration_id) {
      return;
    }

    previousExplorationIdRef.current = exploration.exploration_id;
    requestIdRef.current += 1;
    activeControllerRef.current?.abort();
    activeControllerRef.current = null;
    inFlightRef.current = false;
    setTestPlan(null);
    setGenerationError(null);
    setScopeError(null);
    setGenerationState("idle");
    setIsExecuting(false);
    onExecutionRunningChangeRef.current?.(false);
  }, [exploration.exploration_id]);

  function handleExecutionRunningChange(running: boolean): void {
    setIsExecuting(running);
    onExecutionRunningChangeRef.current?.(running);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      inFlightRef.current ||
      generationState === "generating" ||
      isExecuting
    ) {
      return;
    }

    const submitGuard = evaluateGenerationGuard({
      linkedPlanStatus: mapExistingPlanStatus(existingPlanStatus),
      overwriteConfirmed:
        overwriteConfirmation.key === overwriteConfirmationKey &&
        overwriteConfirmation.confirmed,
      hasExplorationId: Boolean(exploration.exploration_id),
      isGenerating: false,
      isExecuting: false,
    });
    if (!submitGuard.allowed) {
      setGenerationError({
        title: submitGuard.requiresOverwriteConfirmation
          ? "Overwrite confirmation required"
          : "Test generation blocked",
        message:
          submitGuard.helperMessage ??
          "Test generation cannot run until the existing test plan check completes.",
        status: null,
        canRefreshPlanStatus:
          submitGuard.blockedReason === "lookup_error" ||
          submitGuard.blockedReason === "lookup_unknown",
      });
      setGenerationState("error");
      return;
    }

    setTestPlan(null);
    setGenerationError(null);
    setGenerationState("idle");

    const scopeValidation = normalizeScopeInput(scopeInput);
    setScopeError(scopeValidation.valid ? null : scopeValidation.error);
    if (!scopeValidation.valid) {
      setGenerationState("error");
      return;
    }

    const explorationId = exploration.exploration_id;
    if (!explorationId) {
      setGenerationError({
        title: "Saved exploration unavailable",
        message:
          "This exploration does not have a saved exploration ID, so test generation cannot be started.",
        status: null,
      });
      setGenerationState("error");
      return;
    }

    const payload: GenerateFromExplorationRequest = scopeValidation.value
      ? { exploration_id: explorationId, scope: scopeValidation.value }
      : { exploration_id: explorationId };
    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;

    requestIdRef.current = requestId;
    inFlightRef.current = true;
    activeControllerRef.current = controller;
    setGenerationState("generating");

    try {
      const response = await generateTestsFromExploration(payload, {
        signal: controller.signal,
      });
      if (!mountedRef.current || requestIdRef.current !== requestId) {
        return;
      }

      if (response.success !== true) {
        setGenerationError({
          title: "Test generation did not complete",
          message:
            "The exploration is available, but test generation did not complete. You can try again.",
          status: null,
        });
        setGenerationState("error");
        return;
      }

      if (!response.test_plan) {
        setGenerationError({
          title: "Test plan unavailable",
          message:
            "The backend reported success but did not return a test plan. Please try again.",
          status: null,
        });
        setGenerationState("error");
        return;
      }

      setTestPlan(response.test_plan);
      setGenerationState("success");
      setOverwriteConfirmation({
        key: overwriteConfirmationKey,
        confirmed: false,
      });
      onPlanGenerated?.(response.test_plan);
      void onDashboardRefresh?.();
    } catch (error: unknown) {
      if (!mountedRef.current || requestIdRef.current !== requestId) {
        return;
      }
      setGenerationError(formatGenerationError(error));
      setGenerationState("error");
    } finally {
      if (activeControllerRef.current === controller) {
        activeControllerRef.current = null;
        inFlightRef.current = false;
      }
    }
  }

  const scopeDescribedBy = scopeError
    ? `${scopeHintId} ${scopeErrorId}`
    : scopeHintId;
  const isGenerating = generationState === "generating";
  const hasExplorationId = Boolean(exploration.exploration_id);
  const showLinkedPlanPanel = existingPlanStatus !== undefined;
  const mappedPlanStatus = mapExistingPlanStatus(existingPlanStatus);
  const isOverwriteConfirmed =
    overwriteConfirmation.key === overwriteConfirmationKey &&
    overwriteConfirmation.confirmed;
  const generationGuard = evaluateGenerationGuard({
    linkedPlanStatus: mappedPlanStatus,
    overwriteConfirmed: isOverwriteConfirmed,
    hasExplorationId,
    isGenerating,
    isExecuting,
  });
  const requiresOverwrite = requiresOverwriteConfirmation(mappedPlanStatus);
  const formattedDefaultScope = formatOptionalMetadataText(defaultScopeHint, "");

  return (
    <section
      aria-label="Generate tests from exploration"
      className="space-y-4"
    >
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Generate Test Cases</CardTitle>
            <CardDescription>
              Create proposed test cases from the saved exploration evidence above.
              This does not rerun the website exploration.
            </CardDescription>
          </div>
          <Badge variant="accent">Gemini</Badge>
        </CardHeader>
        <CardContent>
          {showLinkedPlanPanel && existingPlanStatus === "loading" ? (
            <div
              role="status"
              aria-live="polite"
              className="mb-4 flex items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-700"
            >
              <span
                className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
                aria-hidden="true"
              />
              <span>
                Checking whether a saved test plan already exists for this
                exploration...
              </span>
            </div>
          ) : null}

          {showLinkedPlanPanel &&
          (existingPlanStatus === "error" ||
            existingPlanStatus === "unknown") ? (
            <div
              role="alert"
              className="mb-4 flex flex-col gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-950 sm:flex-row sm:items-center sm:justify-between"
            >
              <div>
                <p className="font-semibold">
                  Existing test plan status could not be verified
                </p>
                <p className="mt-0.5 text-amber-900">
                  Generation is blocked to prevent overwriting a saved test plan
                  without confirmation. Refresh linked-plan status to continue.
                </p>
              </div>
              {onExistingPlanRefresh ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onExistingPlanRefresh}
                  disabled={isGenerating}
                >
                  Refresh Plan Status
                </Button>
              ) : null}
            </div>
          ) : null}

          {showLinkedPlanPanel && existingPlanStatus === "none" ? (
            <div
              role="status"
              className="mb-4 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-700"
            >
              No saved test plan exists for this exploration yet. Initial
              generation will create and save a new test plan.
            </div>
          ) : null}

          {showLinkedPlanPanel && requiresOverwrite ? (
            <div
              role="region"
              aria-label="Existing saved test plan warning"
              className="mb-4 space-y-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3.5 text-xs leading-5 text-amber-950"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="font-semibold text-amber-950">
                    Saved test plan already exists
                  </p>
                  <p className="mt-1 text-amber-900">
                    Generating from this page replaces the entire saved test
                    plan and all of its test cases (resetting verification status
                    to proposed).
                  </p>
                  {existingPlan ? (
                    <p className="mt-1.5 text-amber-900">
                      Current saved plan: {existingPlan.test_cases_count}{" "}
                      {existingPlan.test_cases_count === 1
                        ? "test case"
                        : "test cases"}{" "}
                      &middot; Status:{" "}
                      <span className="font-medium">{existingPlan.status}</span>
                    </p>
                  ) : null}
                  <p className="mt-1.5 text-amber-900">
                    Targeted blocked-test regeneration is available on the saved
                    test plan detail page and repairs blocked or failed cases
                    without replacing the entire plan.
                  </p>
                </div>
                {existingPlan ? (
                  <Link
                    href={`/test-plans/${encodeURIComponent(existingPlan.id)}`}
                    className="inline-flex h-8 shrink-0 items-center justify-center rounded-md border border-amber-300 bg-white px-3 text-xs font-medium text-amber-950 shadow-xs transition-colors hover:bg-amber-100/70 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                  >
                    Open Saved Test Plan
                  </Link>
                ) : null}
              </div>

              <div className="border-t border-amber-200/80 pt-2.5">
                <label
                  htmlFor={overwriteConfirmId}
                  className="flex cursor-pointer items-start gap-2.5 font-medium text-amber-950"
                >
                  <input
                    id={overwriteConfirmId}
                    type="checkbox"
                    checked={isOverwriteConfirmed}
                    disabled={isGenerating || isExecuting}
                    onChange={(event) =>
                      setOverwriteConfirmation({
                        key: overwriteConfirmationKey,
                        confirmed: event.target.checked,
                      })
                    }
                    className="mt-0.5 h-4 w-4 rounded border-amber-400 text-indigo-600 focus:ring-indigo-600"
                  />
                  <span>
                    I understand that generating a new plan will overwrite the
                    existing saved test plan and its test cases.
                  </span>
                </label>
              </div>
            </div>
          ) : null}

          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            <div>
              <label
                htmlFor={scopeInputId}
                className="block text-xs font-semibold text-slate-700"
              >
                Testing Scope{" "}
                <span className="font-normal text-slate-500">(optional)</span>
              </label>
              <textarea
                id={scopeInputId}
                name="scope"
                rows={2}
                maxLength={MAX_SCOPE_LENGTH}
                placeholder="e.g., Focus on navigation, search, or account creation"
                value={scopeInput}
                disabled={isGenerating}
                onChange={(event) => {
                  setScopeInput(event.target.value);
                  if (scopeError) {
                    setScopeError(null);
                  }
                }}
                aria-invalid={Boolean(scopeError)}
                aria-describedby={scopeDescribedBy}
                className={`mt-1.5 block w-full rounded-lg border bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 shadow-xs transition-colors focus:outline-none focus:ring-2 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500 ${
                  scopeError
                    ? "border-rose-400 focus:border-rose-500 focus:ring-rose-500/20"
                    : "border-slate-300 focus:border-indigo-600 focus:ring-indigo-600/20"
                }`}
              />
              <p id={scopeHintId} className="mt-1.5 text-xs text-slate-500">
                Use this optional scope to guide generation. Empty values are omitted
                from the request; provided scope must be 2&ndash;{MAX_SCOPE_LENGTH} characters.
              </p>
              {formattedDefaultScope ? (
                <p className="mt-1 text-xs text-slate-600">
                  Saved exploration scope used if left blank:{" "}
                  <span className="font-medium text-slate-800">
                    {formattedDefaultScope}
                  </span>
                </p>
              ) : null}
              {scopeError ? (
                <p
                  id={scopeErrorId}
                  role="alert"
                  className="mt-1.5 text-xs font-medium text-rose-600"
                >
                  {scopeError}
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <Button
                type="submit"
                variant="primary"
                disabled={
                  isGenerating || isExecuting || !generationGuard.allowed
                }
                aria-busy={isGenerating}
                leftIcon={
                  isGenerating ? (
                    <span
                      className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white"
                      aria-hidden="true"
                    />
                  ) : null
                }
              >
                {isGenerating
                  ? "Generating Test Cases..."
                  : requiresOverwrite
                    ? "Replace Saved Test Plan"
                    : "Generate Test Cases"}
              </Button>
              {!hasExplorationId ? (
                <span className="text-xs text-slate-500">
                  A saved exploration ID is required for generation.
                </span>
              ) : showLinkedPlanPanel &&
                !generationGuard.allowed &&
                generationGuard.helperMessage &&
                !isGenerating &&
                !isExecuting ? (
                <span className="text-xs text-slate-600">
                  {generationGuard.helperMessage}
                </span>
              ) : null}
            </div>
          </form>

          {isGenerating ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-4 rounded-lg border border-indigo-200 bg-indigo-50/70 px-4 py-3 text-xs leading-5 text-indigo-950"
            >
              Generating proposed test cases from the saved exploration. This may take
              a short while.
            </div>
          ) : null}

          {generationState === "error" && generationError ? (
            <div
              role="alert"
              className="mt-4 flex flex-col gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs leading-5 text-rose-900 sm:flex-row sm:items-center sm:justify-between"
            >
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <p className="font-semibold">{generationError.title}</p>
                  {generationError.status !== null ? (
                    <Badge variant="danger">HTTP {generationError.status}</Badge>
                  ) : null}
                </div>
                <p className="mt-1 text-rose-800">{generationError.message}</p>
              </div>
              {generationError.canRefreshPlanStatus && onExistingPlanRefresh ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onExistingPlanRefresh}
                  disabled={isGenerating}
                >
                  Refresh Plan Status
                </Button>
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      {generationState === "success" && testPlan ? (
        <GeneratedTestPlanSection
          testPlan={testPlan}
          fallbackExplorationId={exploration.exploration_id}
          onExecutionRunningChange={handleExecutionRunningChange}
          onDashboardRefresh={onDashboardRefresh}
        />
      ) : null}
    </section>
  );
}
