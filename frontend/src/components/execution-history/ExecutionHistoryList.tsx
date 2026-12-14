"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { ExecutionHistoryRow } from "@/components/execution-history/ExecutionHistoryRow";
import { isValidProjectId } from "@/components/projects/projectsList";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent } from "@/components/ui/Card";
import { isApiError, listExecutions } from "@/lib/api";
import type {
  ExecutionHistoryItem,
  ListExecutionsQuery,
  PaginatedExecutionsResponse,
} from "@/lib/types/testpilot";

const PAGE_SIZE = 20;
type ExecutionStatusFilter =
  | "all"
  | "passed"
  | "failed"
  | "blocked"
  | "partial"
  | "error";

interface HistoryError {
  title: string;
  message: string;
  status: number | null;
}

type ExecutionsRequestState =
  | { filterKey: string; offset: number; status: "loading" }
  | {
      filterKey: string;
      offset: number;
      status: "success";
      history: PaginatedExecutionsResponse;
    }
  | {
      filterKey: string;
      offset: number;
      status: "error";
      error: HistoryError;
    };

function formatHistoryError(error: unknown): HistoryError {
  if (isApiError(error)) {
    if (error.status === 503) {
      return {
        title: "Execution history unavailable",
        message:
          "PostgreSQL is not configured or execution history is unavailable. Check the backend database connection.",
        status: error.status,
      };
    }
    if (error.status === 404) {
      return {
        title: "Execution history unavailable",
        message: "The requested execution history could not be found.",
        status: error.status,
      };
    }
    if (error.category === "timeout_error") {
      return {
        title: "History request timed out",
        message:
          "The history request took too long. The database may be slow or unavailable.",
        status: error.status,
      };
    }
    if (error.category === "network_error") {
      return {
        title: "Backend unavailable",
        message:
          "Could not reach the backend. Check your connection and try again.",
        status: error.status,
      };
    }
    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Invalid history request",
        message:
          "The selected history filters or pagination values are invalid.",
        status: error.status,
      };
    }
    if (error.status !== null && error.status >= 500) {
      return {
        title: "Execution history unavailable",
        message:
          "The backend could not retrieve execution history. Try again later.",
        status: error.status,
      };
    }
  }

  return {
    title: "Execution history unavailable",
    message:
      "An unexpected error occurred while retrieving execution history. Try again.",
    status: null,
  };
}

export function ExecutionHistoryListLoading() {
  return (
    <Card role="status" aria-live="polite">
      <CardContent className="flex items-center gap-3 py-6 text-sm text-slate-600">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
          aria-hidden="true"
        />
        Loading execution history...
      </CardContent>
    </Card>
  );
}

export function ExecutionHistoryList() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const rawProjectId = searchParams.get("project_id");
  const projectIdFilter = rawProjectId?.trim() || undefined;

  const [statusFilter, setStatusFilter] =
    useState<ExecutionStatusFilter>("all");
  const filterKey = `${projectIdFilter ?? ""}\u0000${statusFilter}`;

  const [requestState, setRequestState] = useState<ExecutionsRequestState>({
    filterKey,
    offset: 0,
    status: "loading",
  });
  const offset = requestState.filterKey === filterKey ? requestState.offset : 0;
  const isCurrentRequest =
    requestState.filterKey === filterKey && requestState.offset === offset;
  const currentRequestState: ExecutionsRequestState = isCurrentRequest
    ? requestState
    : { filterKey, offset, status: "loading" };

  const loading = currentRequestState.status === "loading";
  const history =
    currentRequestState.status === "success"
      ? currentRequestState.history
      : null;
  const error =
    currentRequestState.status === "error"
      ? currentRequestState.error
      : null;
  const currentOffset = history?.offset ?? offset;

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

    if (projectIdFilter && !isValidProjectId(projectIdFilter)) {
      activeControllerRef.current = null;
      requestInFlightRef.current = false;
      queueMicrotask(() => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          filterKey,
          offset,
          status: "error",
          error: {
            title: "Invalid project filter",
            message:
              "The project_id filter is not a valid UUID. Clear the project filter or review the URL query parameters and try again.",
            status: null,
          },
        });
      });
      return;
    }

    const query: ListExecutionsQuery = {
      project_id: projectIdFilter,
      status: statusFilter === "all" ? undefined : statusFilter,
      limit: PAGE_SIZE,
      offset,
    };

    void listExecutions(query, { signal: controller.signal })
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          filterKey,
          offset,
          status: "success",
          history: response,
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
          error: formatHistoryError(caught),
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
  }, [filterKey, offset, projectIdFilter, retryKey, statusFilter]);

  function handleStatusChange(nextStatus: ExecutionStatusFilter): void {
    if (loading || requestInFlightRef.current || nextStatus === statusFilter) {
      return;
    }
    const nextFilterKey = `${projectIdFilter ?? ""}\u0000${nextStatus}`;
    requestInFlightRef.current = true;
    setStatusFilter(nextStatus);
    setRequestState({
      filterKey: nextFilterKey,
      offset: 0,
      status: "loading",
    });
  }

  function handleClearProjectFilter(): void {
    if (loading || requestInFlightRef.current || !projectIdFilter) {
      return;
    }
    const nextParams = new URLSearchParams(searchParams.toString());
    nextParams.delete("project_id");
    const nextQuery = nextParams.toString();
    const nextUrl = nextQuery ? `${pathname}?${nextQuery}` : pathname;
    const nextFilterKey = `\u0000${statusFilter}`;
    requestInFlightRef.current = true;
    setRequestState({
      filterKey: nextFilterKey,
      offset: 0,
      status: "loading",
    });
    router.replace(nextUrl);
  }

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
      history === null ||
      !history.has_more
    ) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      filterKey,
      offset: history.offset + PAGE_SIZE,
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

  const items: ExecutionHistoryItem[] = history?.items ?? [];
  const hasActiveFilter = Boolean(projectIdFilter) || statusFilter !== "all";
  const previousDisabled = currentOffset <= 0 || loading;
  const nextDisabled =
    loading ||
    history === null ||
    history.has_more === false;
  const firstVisible =
    history && history.total > 0 && items.length > 0
      ? Math.min(history.offset + 1, history.total)
      : 0;
  const lastVisible =
    history && history.total > 0 && items.length > 0
      ? Math.min(history.offset + items.length, history.total)
      : 0;

  return (
    <section aria-label="Execution history" className="space-y-5">
      <Card>
        <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-end sm:justify-between">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="execution-status-filter"
                className="block text-xs font-semibold text-slate-700"
              >
                Status filter
              </label>
              <select
                id="execution-status-filter"
                value={statusFilter}
                disabled={loading}
                onChange={(event) =>
                  handleStatusChange(event.target.value as ExecutionStatusFilter)
                }
                className="mt-1.5 min-w-40 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 shadow-xs focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20 disabled:cursor-not-allowed disabled:bg-slate-50"
              >
                <option value="all">All</option>
                <option value="passed">Passed</option>
                <option value="failed">Failed</option>
                <option value="blocked">Blocked</option>
                <option value="partial">Partial</option>
                <option value="error">Error</option>
              </select>
            </div>

            {projectIdFilter ? (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3 py-2">
                <span className="text-xs font-medium text-indigo-900">
                  Project:{" "}
                  <span className="break-all font-mono">{projectIdFilter}</span>
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleClearProjectFilter}
                  disabled={loading}
                >
                  Clear project filter
                </Button>
              </div>
            ) : null}
          </div>
          {history ? (
            <Badge variant="neutral">
              {history.total} {history.total === 1 ? "execution" : "executions"}
            </Badge>
          ) : null}
        </CardContent>
      </Card>

      {loading && history === null ? <ExecutionHistoryListLoading /> : null}

      {error ? (
        <Card role="alert" className="border-rose-200 bg-rose-50">
          <CardContent className="flex flex-col gap-3 py-5 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold text-rose-900">
                  {error.title}
                </p>
                {error.status !== null ? (
                  <Badge variant="danger">HTTP {error.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-xs leading-5 text-rose-800">
                {error.message}
              </p>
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

      {!loading && !error && history ? (
        items.length > 0 ? (
          <div className="space-y-3">
            {items.map((execution) => (
              <ExecutionHistoryRow
                key={execution.id}
                execution={execution}
              />
            ))}
          </div>
        ) : history.total > 0 ? (
          <Card role="status">
            <CardContent className="py-6 text-center">
              <p className="text-sm text-slate-700">
                There are no executions on this page. Use Previous to view earlier executions.
              </p>
            </CardContent>
          </Card>
        ) : (
          <Card>
            <CardContent>
              <div
                role="status"
                className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-8 text-center"
              >
                <p className="text-sm font-semibold text-slate-700">
                  {hasActiveFilter
                    ? "No executions match this filter"
                    : "No execution history yet"}
                </p>
                <p className="mt-1 text-xs leading-5 text-slate-500">
                  {hasActiveFilter
                    ? "Try clearing the project filter or choosing another supported status."
                    : "Completed and persisted execution runs will appear here."}
                </p>
              </div>
            </CardContent>
          </Card>
        )
      ) : null}

      <Card>
        <CardContent className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-xs text-slate-600" aria-live="polite">
            {loading
              ? "Loading execution history..."
              : history
                ? history.total > 0
                  ? items.length > 0
                    ? `Showing ${firstVisible}-${lastVisible} of ${history.total}`
                    : `Showing 0 of ${history.total}`
                  : "Showing 0 executions"
                : "Execution history pagination"}
          </p>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={previousDisabled}
              onClick={handlePrevious}
            >
              Previous
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={nextDisabled}
              aria-busy={loading}
              onClick={handleNext}
            >
              {loading ? "Loading..." : "Next"}
            </Button>
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
