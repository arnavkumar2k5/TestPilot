"use client";

import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { ExplorationEvidenceInspector } from "@/components/exploration/ExplorationEvidenceInspector";
import { ExplorationResultCard } from "@/components/exploration/ExplorationResultCard";
import { ExplorationTestGeneration } from "@/components/exploration/ExplorationTestGeneration";
import { GeneratedTestPlanSection } from "@/components/exploration/GeneratedTestPlanSection";
import {
  DEFAULT_WORKFLOW_MODE,
  WORKFLOW_MODE_OPTIONS,
  deriveCombinedResponseOutcome,
  formatCombinedWorkflowError,
  formatUrlOnlyGenerationError,
  getSafeWebsiteValidationDetails,
  getWorkflowModeOption,
  isAbortError,
  type WorkflowError,
  type WorkflowMode,
} from "@/components/exploration/workflowGeneration";
import { CompassIcon } from "@/components/layout/Icons";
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
  generateTestPlan,
  inspectAndGenerateTests,
  isApiError,
  runExploration,
} from "@/lib/api";
import type {
  TestPlan,
  WebsiteExploration,
  WebsiteRequest,
} from "@/lib/types/testpilot";
import {
  MAX_SCOPE_LENGTH,
  MAX_URL_LENGTH,
  normalizeScopeInput,
  validateTargetUrl,
} from "@/lib/validation/url";

type WorkflowOutcome =
  | {
      kind: "combined_complete";
      exploration: WebsiteExploration;
      testPlan: TestPlan;
    }
  | {
      kind: "combined_partial";
      exploration: WebsiteExploration;
      sourceScope: string;
      title: string;
      message: string;
    }
  | {
      kind: "explore_only_complete";
      exploration: WebsiteExploration;
      sourceScope: string;
    }
  | {
      kind: "url_only_complete";
      testPlan: TestPlan;
      sourceUrl: string;
      sourceScope: string;
    };

type WorkflowRequestStatus = "idle" | "submitting" | "completed" | "error";

function getExploreOnlyHttpErrorMessage(status: number | null): string {
  switch (status) {
    case 400:
      return "The request was rejected. Check the URL and testing scope.";
    case 401:
    case 403:
      return "The request is not authorized. Check backend access and configuration.";
    case 404:
      return "The exploration endpoint was not found. Check that the backend is available.";
    case 409:
      return "An exploration for this URL and scope may already be running. Wait and retry.";
    case 422:
      return "The URL or testing scope was not accepted. Check the requirements and try again.";
    case 429:
      return "Too many requests. Wait briefly and try again.";
    case 502:
    case 503:
      return "The exploration service is temporarily unavailable. Try again later.";
    case 504:
      return "The backend exploration timed out. It may still be running; wait before retrying.";
    default:
      return status !== null && status >= 500
        ? "The backend could not complete the exploration. Try again later."
        : "The exploration request failed. Check the URL and testing scope.";
  }
}

function formatExplorationError(error: unknown): WorkflowError {
  if (isApiError(error)) {
    const titleByCategory = {
      validation_error: "Request validation failed",
      timeout_error: "Exploration request timed out",
      network_error: "Unable to reach backend API",
      aborted: "Exploration request was cancelled",
      parse_error: "Unexpected backend response format",
      http_error:
        error.status === 409
          ? "Duplicate exploration in progress"
          : error.status === 503
            ? "Exploration service unavailable"
            : error.status === 504
              ? "Exploration timed out on backend"
              : "Exploration request failed",
      lock_timeout: "Exploration could not be saved",
      write_failure: "Exploration could not be saved",
      database_error: "Exploration could not be saved",
      persistence_error: "Exploration could not be saved",
    } as const;

    const messageByCategory = {
      validation_error: getExploreOnlyHttpErrorMessage(error.status),
      timeout_error:
        "The request timed out. The backend operation may still be running; wait before retrying.",
      network_error:
        "Could not reach the backend. Check your connection and try again.",
      aborted: "The exploration request was cancelled. You can try again.",
      parse_error:
        "The backend returned an unexpected response. Try again, and contact support if this continues.",
      http_error: getExploreOnlyHttpErrorMessage(error.status),
      lock_timeout:
        "The exploration could not be saved because the service was busy. Try again later.",
      write_failure: "The exploration could not be saved. Try again later.",
      database_error:
        "The exploration could not be saved because of a service issue. Try again later.",
      persistence_error:
        "The exploration could not be saved because of a service issue. Try again later.",
    } as const;

    return {
      title: titleByCategory[error.category] ?? "Exploration request failed",
      message:
        messageByCategory[error.category] ??
        getExploreOnlyHttpErrorMessage(error.status),
      details:
        error.category === "validation_error"
          ? getSafeWebsiteValidationDetails(error)
          : [],
      status: error.status,
      category: error.category,
    };
  }

  return {
    title: "Unexpected error",
    message:
      "An unexpected error occurred while running the website exploration. Please try again.",
    details: [],
    status: null,
    category: null,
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

export interface ExplorationWorkflowProps {
  onDashboardRefresh?: () => void;
}

export function ExplorationWorkflow({
  onDashboardRefresh,
}: ExplorationWorkflowProps) {
  const urlInputId = useId();
  const urlHintId = useId();
  const urlErrorId = useId();
  const scopeInputId = useId();
  const scopeHintId = useId();
  const scopeErrorId = useId();

  const [mode, setMode] = useState<WorkflowMode>(DEFAULT_WORKFLOW_MODE);
  const [urlInput, setUrlInput] = useState("");
  const [scopeInput, setScopeInput] = useState("");
  const [urlError, setUrlError] = useState<string | null>(null);
  const [scopeError, setScopeError] = useState<string | null>(null);

  const [requestStatus, setRequestStatus] =
    useState<WorkflowRequestStatus>("idle");
  const [outcome, setOutcome] = useState<WorkflowOutcome | null>(null);
  const [apiError, setApiError] = useState<WorkflowError | null>(null);
  const [requestCancelled, setRequestCancelled] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [isChildExecutionRunning, setIsChildExecutionRunning] = useState(false);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  const activeControllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);
  const startedAtRef = useRef<number | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      inFlightRef.current = false;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      startedAtRef.current = null;
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, []);

  const isSubmitting = requestStatus === "submitting";
  const activeModeOption = getWorkflowModeOption(mode);

  useEffect(() => {
    if (!isSubmitting || startedAtRef.current === null) {
      return;
    }

    const requestId = requestIdRef.current;
    const startedAt = startedAtRef.current;
    const intervalId = setInterval(() => {
      if (mountedRef.current && requestIdRef.current === requestId) {
        setElapsedSeconds(Math.floor((Date.now() - startedAt) / 1000));
      }
    }, 1000);
    timerRef.current = intervalId;

    return () => {
      clearInterval(intervalId);
      if (timerRef.current === intervalId) {
        timerRef.current = null;
      }
    };
  }, [isSubmitting]);

  function stopElapsedTimer(): void {
    if (timerRef.current !== null) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    startedAtRef.current = null;
    if (mountedRef.current) {
      setElapsedSeconds(0);
    }
  }

  function handleModeChange(nextMode: WorkflowMode): void {
    if (
      isSubmitting ||
      inFlightRef.current ||
      isChildExecutionRunning ||
      nextMode === mode
    ) {
      return;
    }

    requestIdRef.current += 1;
    setMode(nextMode);
    setOutcome(null);
    setApiError(null);
    setRequestCancelled(false);
    setRequestStatus("idle");
    setIsChildExecutionRunning(false);
  }

  function handleCancel(): void {
    const controller = activeControllerRef.current;
    if (!controller || !inFlightRef.current) {
      return;
    }

    controller.abort();
    requestIdRef.current += 1;
    activeControllerRef.current = null;
    inFlightRef.current = false;
    stopElapsedTimer();
    setRequestStatus("idle");
    setRequestCancelled(true);
    setApiError(null);
  }

  async function runWorkflow(
    targetMode: WorkflowMode,
    rawUrl: string,
    rawScope: string,
  ): Promise<void> {
    if (inFlightRef.current || isSubmitting || isChildExecutionRunning) {
      return;
    }

    const urlValidation = validateTargetUrl(rawUrl);
    const scopeValidation = normalizeScopeInput(rawScope);

    setUrlError(urlValidation.valid ? null : urlValidation.error);
    setScopeError(scopeValidation.valid ? null : scopeValidation.error);

    if (!urlValidation.valid || !scopeValidation.valid) {
      setApiError(null);
      if (requestStatus === "error") {
        setRequestStatus("idle");
      }
      return;
    }

    const payload: WebsiteRequest = scopeValidation.value
      ? { url: urlValidation.value, scope: scopeValidation.value }
      : { url: urlValidation.value };
    const normalizedScopeText = scopeValidation.value ?? "";

    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    activeControllerRef.current = controller;
    inFlightRef.current = true;
    startedAtRef.current = Date.now();
    setOutcome(null);
    setIsChildExecutionRunning(false);
    setRequestStatus("submitting");
    setRequestCancelled(false);
    setElapsedSeconds(0);
    setApiError(null);

    try {
      if (targetMode === "url_only") {
        const testPlan = await generateTestPlan(payload, {
          signal: controller.signal,
        });
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setOutcome({
          kind: "url_only_complete",
          testPlan,
          sourceUrl: urlValidation.value,
          sourceScope: normalizedScopeText,
        });
        setRequestStatus("completed");
        void onDashboardRefresh?.();
        return;
      }

      if (targetMode === "explore_only") {
        const exploration = await runExploration(payload, {
          signal: controller.signal,
        });
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setOutcome({
          kind: "explore_only_complete",
          exploration,
          sourceScope: normalizedScopeText,
        });
        setRequestStatus("completed");
        void onDashboardRefresh?.();
        return;
      }

      const combinedResponse = await inspectAndGenerateTests(payload, {
        signal: controller.signal,
      });
      if (!mountedRef.current || requestIdRef.current !== requestId) {
        return;
      }

      const derived = deriveCombinedResponseOutcome(combinedResponse);
      if (derived.kind === "complete") {
        setOutcome({
          kind: "combined_complete",
          exploration: derived.exploration,
          testPlan: derived.testPlan,
        });
        setRequestStatus("completed");
        void onDashboardRefresh?.();
        return;
      }

      if (derived.kind === "partial_exploration_saved") {
        setOutcome({
          kind: "combined_partial",
          exploration: derived.exploration,
          sourceScope: normalizedScopeText,
          title: derived.title,
          message: derived.message,
        });
        setRequestStatus("completed");
        void onDashboardRefresh?.();
        return;
      }

      setApiError({
        title: derived.title,
        message: derived.message,
        details: [],
        status: null,
        category: null,
      });
      setRequestStatus("error");
    } catch (error: unknown) {
      if (!mountedRef.current || requestIdRef.current !== requestId) {
        return;
      }

      if (isAbortError(error)) {
        setRequestStatus("idle");
        setRequestCancelled(true);
        setApiError(null);
      } else {
        const formatted =
          targetMode === "url_only"
            ? formatUrlOnlyGenerationError(error)
            : targetMode === "explore_only"
              ? formatExplorationError(error)
              : formatCombinedWorkflowError(error);
        setApiError(formatted);
        setRequestStatus("error");
      }
    } finally {
      if (requestIdRef.current === requestId) {
        activeControllerRef.current = null;
        inFlightRef.current = false;
        stopElapsedTimer();
      }
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await runWorkflow(mode, urlInput, scopeInput);
  }

  function handleUpgradeToCombined(): void {
    if (
      inFlightRef.current ||
      isSubmitting ||
      isChildExecutionRunning ||
      outcome?.kind !== "url_only_complete"
    ) {
      return;
    }

    const nextUrl = outcome.sourceUrl;
    const nextScope = outcome.sourceScope;
    requestIdRef.current += 1;
    setMode("combined");
    setUrlInput(nextUrl);
    setScopeInput(nextScope);
    setUrlError(null);
    setScopeError(null);
    void runWorkflow("combined", nextUrl, nextScope);
  }

  const urlDescribedBy = urlError ? `${urlHintId} ${urlErrorId}` : urlHintId;
  const scopeDescribedBy = scopeError
    ? `${scopeHintId} ${scopeErrorId}`
    : scopeHintId;
  const controlsDisabled = isSubmitting || isChildExecutionRunning;

  return (
    <section
      id="exploration-workflow"
      aria-label="Website testing workflow"
      className="space-y-5"
    >
      <Card>
        <CardHeader>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>Generate Website Test Plan</CardTitle>
              <Badge variant="neutral">Read-Only</Badge>
              <Badge variant="accent">{activeModeOption.badgeLabel}</Badge>
            </div>
            <CardDescription>
              Choose combined exploration and grounded generation, step-by-step
              exploration, or a fast URL-only proposed plan.
            </CardDescription>
          </div>
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
            <CompassIcon className="h-4 w-4" aria-hidden="true" />
          </span>
        </CardHeader>

        <CardContent>
          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            <fieldset disabled={controlsDisabled} className="space-y-2">
              <legend className="text-xs font-semibold text-slate-700">
                Workflow Mode
              </legend>
              <div className="grid gap-3 md:grid-cols-3">
                {WORKFLOW_MODE_OPTIONS.map((option) => {
                  const selected = mode === option.value;
                  return (
                    <label
                      key={option.value}
                      className={`flex items-start gap-2.5 rounded-lg border px-3.5 py-3 text-left transition-colors ${
                        controlsDisabled
                          ? "cursor-not-allowed opacity-70"
                          : "cursor-pointer hover:border-slate-300"
                      } ${
                        selected
                          ? "border-indigo-500 bg-indigo-50/60 ring-1 ring-inset ring-indigo-500/30"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <input
                        type="radio"
                        name="workflow-mode"
                        value={option.value}
                        checked={selected}
                        onChange={() => handleModeChange(option.value)}
                        className="mt-1 h-4 w-4 shrink-0 border-slate-300 text-indigo-600 focus:ring-indigo-600"
                      />
                      <span className="min-w-0">
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span className="text-xs font-semibold text-slate-900">
                            {option.shortLabel}
                          </span>
                          <Badge
                            variant={selected ? "accent" : "neutral"}
                          >
                            {option.badgeLabel}
                          </Badge>
                        </span>
                        <span className="mt-1 block text-xs leading-5 text-slate-600">
                          {option.description}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            <div>
              <label
                htmlFor={urlInputId}
                className="block text-xs font-semibold text-slate-700"
              >
                Target Website URL{" "}
                <span className="text-rose-600" aria-hidden="true">
                  *
                </span>
              </label>
              <input
                id={urlInputId}
                name="url"
                type="url"
                required
                maxLength={MAX_URL_LENGTH}
                placeholder="https://example.com"
                value={urlInput}
                disabled={controlsDisabled}
                onChange={(event) => {
                  setUrlInput(event.target.value);
                  if (urlError) {
                    setUrlError(null);
                  }
                }}
                aria-required="true"
                aria-invalid={Boolean(urlError)}
                aria-describedby={urlDescribedBy}
                className={`mt-1.5 block w-full rounded-lg border bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 shadow-xs transition-colors focus:outline-none focus:ring-2 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500 ${
                  urlError
                    ? "border-rose-400 focus:border-rose-500 focus:ring-rose-500/20"
                    : "border-slate-300 focus:border-indigo-600 focus:ring-indigo-600/20"
                }`}
              />
              <p id={urlHintId} className="mt-1.5 text-xs text-slate-500">
                Enter a public http:// or https:// URL (up to {MAX_URL_LENGTH}{" "}
                characters). Backend SSRF and DNS checks remain authoritative.
              </p>
              {urlError ? (
                <p
                  id={urlErrorId}
                  role="alert"
                  className="mt-1.5 text-xs font-medium text-rose-600"
                >
                  {urlError}
                </p>
              ) : null}
            </div>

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
                placeholder="e.g., Core navigation, login form, and interactive controls"
                value={scopeInput}
                disabled={controlsDisabled}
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
                Leaving this empty uses the backend&apos;s default testing scope
                (2&ndash;{MAX_SCOPE_LENGTH} characters when provided).
              </p>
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

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <Button
                type="submit"
                variant="primary"
                size="md"
                disabled={controlsDisabled}
                aria-busy={isSubmitting}
                leftIcon={
                  isSubmitting ? (
                    <span
                      className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white"
                      aria-hidden="true"
                    />
                  ) : (
                    <CompassIcon className="h-4 w-4" />
                  )
                }
              >
                {isSubmitting
                  ? activeModeOption.submittingLabel
                  : activeModeOption.submitLabel}
              </Button>
              <span className="text-xs text-slate-500">
                {activeModeOption.footerHint}
              </span>
            </div>
          </form>

          {isSubmitting ? (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-indigo-50/70 px-4 py-3">
              <div
                role="status"
                aria-live="polite"
                className="flex items-start gap-3 text-xs leading-5 text-indigo-950"
              >
                <span
                  className="mt-0.5 h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-indigo-300 border-t-indigo-600"
                  aria-hidden="true"
                />
                <div>
                  <p className="font-semibold">
                    {activeModeOption.submittingLabel}
                  </p>
                  <p className="mt-0.5 text-indigo-900/80">
                    {activeModeOption.timeoutNotice}
                  </p>
                  <p
                    className="mt-1 font-medium text-indigo-900"
                    aria-live="off"
                  >
                    Elapsed time: {formatElapsedTime(elapsedSeconds)}
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleCancel}
                aria-label={activeModeOption.cancelLabel}
              >
                {activeModeOption.cancelLabel}
              </Button>
            </div>
          ) : null}

          {requestCancelled ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-900"
            >
              Request cancelled in this browser. The backend operation may
              continue running.
            </div>
          ) : null}

          {requestStatus === "error" && apiError ? (
            <div
              role="alert"
              className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs leading-5 text-rose-900"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold">{apiError.title}</p>
                {apiError.status !== null ? (
                  <Badge variant="danger">HTTP {apiError.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-rose-800">{apiError.message}</p>
              {apiError.details.length > 0 ? (
                <ul className="mt-2 list-disc space-y-0.5 pl-4 text-rose-800">
                  {apiError.details.map((detail, idx) => (
                    <li key={`${detail}-${idx}`}>{detail}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      {requestStatus === "completed" &&
      outcome?.kind === "combined_complete" ? (
        <>
          <ExplorationResultCard exploration={outcome.exploration} />
          <ExplorationEvidenceInspector exploration={outcome.exploration} />
          <GeneratedTestPlanSection
            testPlan={outcome.testPlan}
            fallbackExplorationId={outcome.exploration.exploration_id}
            onExecutionRunningChange={setIsChildExecutionRunning}
            onDashboardRefresh={onDashboardRefresh}
          />
        </>
      ) : null}

      {requestStatus === "completed" &&
      outcome?.kind === "combined_partial" ? (
        <>
          <div
            role="alert"
            className="rounded-xl border border-amber-300 bg-amber-50 px-5 py-4 text-xs leading-5 text-amber-950"
          >
            <p className="text-sm font-semibold">{outcome.title}</p>
            <p className="mt-1 text-amber-900">{outcome.message}</p>
          </div>
          <ExplorationResultCard exploration={outcome.exploration} />
          <ExplorationEvidenceInspector exploration={outcome.exploration} />
          <ExplorationTestGeneration
            exploration={outcome.exploration}
            defaultScopeHint={outcome.sourceScope}
            onExecutionRunningChange={setIsChildExecutionRunning}
            onDashboardRefresh={onDashboardRefresh}
          />
        </>
      ) : null}

      {requestStatus === "completed" &&
      outcome?.kind === "explore_only_complete" ? (
        <>
          <ExplorationResultCard exploration={outcome.exploration} />
          <ExplorationEvidenceInspector exploration={outcome.exploration} />
          <ExplorationTestGeneration
            exploration={outcome.exploration}
            defaultScopeHint={outcome.sourceScope}
            onExecutionRunningChange={setIsChildExecutionRunning}
            onDashboardRefresh={onDashboardRefresh}
          />
        </>
      ) : null}

      {requestStatus === "completed" &&
      outcome?.kind === "url_only_complete" ? (
        <GeneratedTestPlanSection
          testPlan={outcome.testPlan}
          onUpgradeToExploration={handleUpgradeToCombined}
          upgradeDisabled={controlsDisabled}
          onDashboardRefresh={onDashboardRefresh}
        />
      ) : null}
    </section>
  );
}
