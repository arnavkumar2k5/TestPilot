"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui";
import { isApiError, listTestPlans } from "@/lib/api";
import type {
  ListTestPlansQuery,
  PaginatedTestPlansResponse,
  TestPlanSummaryItem,
} from "@/lib/types/testpilot";

const PAGE_SIZE = 20;

interface PlansError {
  title: string;
  message: string;
  status: number | null;
}

type PlansRequestState =
  | { filterKey: string; offset: number; status: "loading" }
  | {
      filterKey: string;
      offset: number;
      status: "success";
      plans: PaginatedTestPlansResponse;
    }
  | {
      filterKey: string;
      offset: number;
      status: "error";
      error: PlansError;
    };

function formatPlansError(error: unknown): PlansError {
  if (isApiError(error)) {
    if (error.status === 503) {
      return {
        title: "Saved test plans unavailable",
        message:
          "PostgreSQL is not configured or the database is unavailable. Saved test plan browsing requires a working PostgreSQL connection.",
        status: error.status,
      };
    }
    if (error.category === "timeout_error") {
      return {
        title: "Test plan request timed out",
        message: "The database took too long to respond. Try again.",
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
    if (error.category === "validation_error") {
      return {
        title: "Invalid test plan filter",
        message:
          "The project or exploration filter is invalid. Review the URL query parameters and try again.",
        status: error.status,
      };
    }
    if (error.status !== null && error.status >= 500) {
      return {
        title: "Saved test plans unavailable",
        message: "The backend could not retrieve saved test plans. Try again later.",
        status: error.status,
      };
    }
  }

  return {
    title: "Saved test plans unavailable",
    message: "An unexpected error occurred while retrieving saved test plans.",
    status: null,
  };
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

function formatStatus(status: string): string {
  return status.replaceAll("_", " ");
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

export function SavedTestPlanCard({ plan }: { plan: TestPlanSummaryItem }) {
  return (
    <Link
      href={`/test-plans/${encodeURIComponent(plan.id)}`}
      aria-label={`View saved test plan for ${plan.url}`}
      className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
    >
      <Card className="transition-colors hover:border-slate-300">
        <CardHeader>
          <div className="min-w-0">
            <CardTitle className="break-all font-mono">{plan.url}</CardTitle>
            <CardDescription>Created {formatDate(plan.created_at)}</CardDescription>
          </div>
          <div className="flex shrink-0 flex-wrap justify-end gap-2">
            <Badge variant={getStatusVariant(plan.status)} dot>
              {formatStatus(plan.status)}
            </Badge>
            {plan.exploration_status ? (
              <Badge variant={getStatusVariant(plan.exploration_status)}>
                Exploration: {formatStatus(plan.exploration_status)}
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent>
          <p className="text-sm leading-6 text-slate-700">{plan.summary}</p>
          <dl className="mt-4 grid gap-3 sm:grid-cols-2">
            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Test cases
              </dt>
              <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">
                {plan.test_cases_count}
              </dd>
            </div>
            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Model
              </dt>
              <dd className="mt-1 break-words text-sm text-slate-900">{plan.model}</dd>
            </div>
          </dl>
        </CardContent>
      </Card>
    </Link>
  );
}

export function SavedTestPlanListLoading() {
  return (
    <Card role="status" aria-live="polite">
      <CardContent className="flex items-center gap-3 py-6 text-sm text-slate-600">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600"
          aria-hidden="true"
        />
        Loading saved test plans...
      </CardContent>
    </Card>
  );
}

export function SavedTestPlanList() {
  const searchParams = useSearchParams();
  const projectId = searchParams.get("project_id") || undefined;
  const explorationId = searchParams.get("exploration_id") || undefined;
  const filterKey = `${projectId ?? ""}\u0000${explorationId ?? ""}`;
  const [requestState, setRequestState] = useState<PlansRequestState>({
    filterKey,
    offset: 0,
    status: "loading",
  });
  const offset = requestState.filterKey === filterKey ? requestState.offset : 0;
  const isCurrentRequest =
    requestState.filterKey === filterKey && requestState.offset === offset;
  const currentRequestState: PlansRequestState = isCurrentRequest
    ? requestState
    : { filterKey, offset, status: "loading" };
  const loading = currentRequestState.status === "loading";
  const plans =
    currentRequestState.status === "success"
      ? currentRequestState.plans
      : null;
  const error =
    currentRequestState.status === "error"
      ? currentRequestState.error
      : null;
  const currentOffset = plans?.offset ?? offset;
  const [retryKey, setRetryKey] = useState(0);
  const mountedRef = useRef(true);
  const requestIdRef = useRef(0);
  const requestInFlightRef = useRef(false);
  const activeControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      requestInFlightRef.current = false;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    activeControllerRef.current?.abort();
    activeControllerRef.current = controller;
    requestInFlightRef.current = true;

    const query: ListTestPlansQuery = {
      project_id: projectId,
      exploration_id: explorationId,
      limit: PAGE_SIZE,
      offset,
    };

    void listTestPlans(query, { signal: controller.signal })
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          filterKey,
          offset,
          status: "success",
          plans: response,
        });
      })
      .catch((caught: unknown) => {
        if (
          !mountedRef.current ||
          requestIdRef.current !== requestId ||
          controller.signal.aborted
        ) {
          return;
        }
        setRequestState({
          filterKey,
          offset,
          status: "error",
          error: formatPlansError(caught),
        });
      })
      .finally(() => {
        if (
          mountedRef.current &&
          requestIdRef.current === requestId &&
          activeControllerRef.current === controller
        ) {
          activeControllerRef.current = null;
          requestInFlightRef.current = false;
        }
      });

    return () => {
      controller.abort();
      if (activeControllerRef.current === controller) {
        activeControllerRef.current = null;
      }
    };
  }, [explorationId, filterKey, offset, projectId, retryKey]);

  function handlePrevious(): void {
    if (loading || requestInFlightRef.current || currentOffset <= 0) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      filterKey,
      offset: Math.max(0, currentOffset - PAGE_SIZE),
      status: "loading",
    });
  }

  function handleNext(): void {
    if (
      loading ||
      requestInFlightRef.current ||
      plans === null ||
      !plans.has_more
    ) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      filterKey,
      offset: plans.offset + PAGE_SIZE,
      status: "loading",
    });
  }

  function handleRetry(): void {
    if (loading || requestInFlightRef.current) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({ filterKey, offset, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  const firstVisible =
    plans && plans.total > 0
      ? Math.min(plans.offset + 1, plans.total)
      : 0;
  const lastVisible =
    plans && plans.total > 0
      ? Math.min(plans.offset + plans.items.length, plans.total)
      : 0;
  const previousDisabled = loading || currentOffset <= 0;
  const nextDisabled = loading || plans === null || !plans.has_more;

  return (
    <section aria-label="Saved test plans" className="space-y-5">
      {loading && plans === null ? <SavedTestPlanListLoading /> : null}

      {error ? (
        <Card role="alert" className="border-rose-200 bg-rose-50">
          <CardContent className="flex flex-col gap-3 py-5 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold text-rose-900">{error.title}</p>
                {error.status !== null ? (
                  <Badge variant="danger">HTTP {error.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-sm leading-5 text-rose-800">{error.message}</p>
            </div>
            <Button
              type="button"
              variant="outline"
              onClick={handleRetry}
              disabled={loading}
            >
              Try again
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !error && plans?.items.length === 0 && plans.total === 0 ? (
        <Card>
          <CardContent className="py-8 text-center">
            <h2 className="text-sm font-semibold text-slate-900">
              {projectId || explorationId
                ? "No matching saved test plans"
                : "No saved test plans yet"}
            </h2>
            <p className="mt-1 text-sm leading-5 text-slate-600">
              {projectId || explorationId
                ? "No saved plans match the current project or exploration filter."
                : "Generate a test plan from Overview to see it here."}
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !error && plans?.items.length === 0 && plans.total > 0 ? (
        <Card>
          <CardContent className="py-6 text-center">
            <p className="text-sm text-slate-700">
              There are no plans on this page. Use Previous to view earlier plans.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!error && plans && plans.items.length > 0 ? (
        <div className="space-y-4">
          {plans.items.map((plan) => (
            <SavedTestPlanCard key={plan.id} plan={plan} />
          ))}
        </div>
      ) : null}

      <Card>
        <CardContent className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p aria-live="polite" className="text-xs text-slate-600">
            {loading
              ? "Loading saved test plans..."
              : plans
                ? plans.total === 0
                  ? "0 saved test plans"
                  : `Showing ${firstVisible}–${lastVisible} of ${plans.total} saved test plans`
                : "Saved test plan pagination"}
          </p>
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handlePrevious}
              disabled={previousDisabled}
            >
              Previous
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleNext}
              disabled={nextDisabled}
              aria-busy={loading}
            >
              {loading ? "Loading..." : "Next"}
            </Button>
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
