"use client";

import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import { ExplorationTestCaseCard } from "@/components/exploration/ExplorationTestCaseCard";
import {
  generateTestsFromExploration,
  isApiError,
  type ApiErrorCategory,
} from "@/lib/api";
import type {
  GenerateFromExplorationRequest,
  TestPlan,
  WebsiteExploration,
} from "@/lib/types/testpilot";
import { MAX_SCOPE_LENGTH, normalizeScopeInput } from "@/lib/validation/url";

type GenerationState = "idle" | "generating" | "success" | "error";
const MAX_SELECTED_TESTS = 12;

interface GenerationError {
  title: string;
  message: string;
  status: number | null;
}

function getHttpErrorMessage(status: number | null): string {
  switch (status) {
    case 404:
      return "The saved exploration could not be found.";
    case 409:
      return "A conflicting request is in progress. Wait briefly and try again.";
    case 422:
      return "The saved exploration or testing scope was not accepted. Check the scope and try again.";
    case 429:
      return "The generation service is busy. Wait briefly and try again.";
    case 502:
    case 503:
      return "The generation service is temporarily unavailable. Try again later.";
    case 504:
      return "Test generation timed out. The backend operation may still be running.";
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
        "Test generation timed out. The backend operation may still be running; wait before retrying.",
      network_error:
        "Could not reach the backend. Check your connection and try again.",
      aborted:
        "The request was cancelled in this browser. The backend operation may continue running.",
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

    return {
      title:
        error.category === "aborted"
          ? "Generation request cancelled"
          : error.category === "timeout_error"
            ? "Generation request timed out"
            : error.category === "network_error"
              ? "Backend unavailable"
              : error.category === "validation_error"
                ? "Generation request rejected"
                : "Test generation failed",
      message: messages[error.category],
      status: error.status,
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
        "The request was cancelled in this browser. The backend operation may continue running.",
      status: null,
    };
  }

  return {
    title: "Test generation failed",
    message: "An unexpected error occurred during test generation. Please try again.",
    status: null,
  };
}

export interface ExplorationTestGenerationProps {
  exploration: WebsiteExploration;
}

export function ExplorationTestGeneration({
  exploration,
}: ExplorationTestGenerationProps) {
  const scopeInputId = useId();
  const scopeHintId = useId();
  const scopeErrorId = useId();
  const [scopeInput, setScopeInput] = useState("");
  const [scopeError, setScopeError] = useState<string | null>(null);
  const [generationState, setGenerationState] = useState<GenerationState>("idle");
  const [generationError, setGenerationError] = useState<GenerationError | null>(null);
  const [testPlan, setTestPlan] = useState<TestPlan | null>(null);
  const [selectedTestIds, setSelectedTestIds] = useState<string[]>([]);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  const activeControllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);
  const previousExplorationIdRef = useRef(exploration.exploration_id);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      inFlightRef.current = false;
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
    setSelectedTestIds([]);
    setGenerationError(null);
    setScopeError(null);
    setGenerationState("idle");
  }, [exploration.exploration_id]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlightRef.current || generationState === "generating") {
      return;
    }

    setTestPlan(null);
    setSelectedTestIds([]);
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

      setSelectedTestIds([]);
      setTestPlan(response.test_plan);
      setGenerationState("success");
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
  const generatedTestCases = testPlan?.test_cases ?? [];
  const selectionLimitReached = selectedTestIds.length >= MAX_SELECTED_TESTS;

  function handleSelectionChange(testId: string, selected: boolean): void {
    setSelectedTestIds((currentSelection) => {
      if (!selected) {
        return currentSelection.filter((selectedId) => selectedId !== testId);
      }

      if (
        currentSelection.includes(testId) ||
        currentSelection.length >= MAX_SELECTED_TESTS
      ) {
        return currentSelection;
      }

      const selectedCase = generatedTestCases.find(
        (testCase) => testCase.test_id === testId,
      );
      if (
        !selectedCase ||
        selectedCase.execution_readiness !== "deterministic_executable" ||
        selectedCase.manual_review_required !== false
      ) {
        return currentSelection;
      }

      return [...currentSelection, testId];
    });
  }

  return (
    <section aria-label="Generate tests from exploration" className="space-y-4">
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
                disabled={isGenerating || !hasExplorationId}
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
                {isGenerating ? "Generating Test Cases..." : "Generate Test Cases"}
              </Button>
              {!hasExplorationId ? (
                <span className="text-xs text-slate-500">
                  A saved exploration ID is required for generation.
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
              className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs leading-5 text-rose-900"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold">{generationError.title}</p>
                {generationError.status !== null ? (
                  <Badge variant="danger">HTTP {generationError.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-rose-800">{generationError.message}</p>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {generationState === "success" && testPlan ? (
        <Card aria-labelledby="generated-plan-heading">
          <CardHeader>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle id="generated-plan-heading">
                  Test Cases Generated
                </CardTitle>
                <Badge variant="warning">Proposed</Badge>
              </div>
              <CardDescription>
                Generated cases have not been executed or verified.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
                <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                  Website URL
                </dt>
                <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                  {testPlan.url}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
                <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                  Model
                </dt>
                <dd className="mt-1 text-sm text-slate-900">{testPlan.model}</dd>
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
              <p className="mt-1.5 text-sm leading-6 text-slate-700">
                {testPlan.summary}
              </p>
            </div>
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900">
              {testPlan.disclaimer}
            </p>
            {generatedTestCases.length > 0 ? (
              <section aria-labelledby="generated-test-cases-heading" className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3
                    id="generated-test-cases-heading"
                    className="text-sm font-semibold text-slate-900"
                  >
                    Generated test cases
                  </h3>
                  <p
                    className="text-xs font-medium text-slate-600"
                    aria-live="polite"
                  >
                    {selectedTestIds.length} of {MAX_SELECTED_TESTS} tests selected
                  </p>
                </div>
                <p className="text-xs text-slate-500">
                  Only execution candidates can be selected. The backend performs
                  additional eligibility checks; selection does not guarantee execution.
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
                    selectionDisabled={selectionLimitReached}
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
      ) : null}
    </section>
  );
}
