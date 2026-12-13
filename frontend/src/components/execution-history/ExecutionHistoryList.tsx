"use client";

import { useEffect, useRef, useState } from "react";

import { ExecutionHistoryRow } from "@/components/execution-history/ExecutionHistoryRow";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent } from "@/components/ui/Card";
import { isApiError, listExecutions } from "@/lib/api";
import type {
  ExecutionHistoryItem,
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
    if (error.category === "validation_error") {
      return {
        title: "Invalid history request",
        message: "The selected history filters or pagination values are invalid.",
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

export function ExecutionHistoryList() {
  const [statusFilter, setStatusFilter] =
    useState<ExecutionStatusFilter>("all");
  const [offset, setOffset] = useState(0);
  const [history, setHistory] =
    useState<PaginatedExecutionsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<HistoryError | null>(null);
  const mountedRef = useRef(true);
  const requestIdRef = useRef(0);
  const activeControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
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

    void listExecutions(
      {
        status: statusFilter === "all" ? undefined : statusFilter,
        limit: PAGE_SIZE,
        offset,
      },
      { signal: controller.signal },
    )
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setHistory(response);
      })
      .catch((caught: unknown) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setHistory(null);
        setError(formatHistoryError(caught));
      })
      .finally(() => {
        if (
          mountedRef.current &&
          requestIdRef.current === requestId &&
          activeControllerRef.current === controller
        ) {
          activeControllerRef.current = null;
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
      if (activeControllerRef.current === controller) {
        activeControllerRef.current = null;
      }
    };
  }, [offset, statusFilter]);

  function handleStatusChange(nextStatus: ExecutionStatusFilter): void {
    setLoading(true);
    setError(null);
    setHistory(null);
    setStatusFilter(nextStatus);
    setOffset(0);
  }

  function handlePrevious(): void {
    setLoading(true);
    setError(null);
    setHistory(null);
    setOffset(Math.max(0, offset - PAGE_SIZE));
  }

  function handleNext(): void {
    setLoading(true);
    setError(null);
    setHistory(null);
    setOffset(offset + PAGE_SIZE);
  }

  const items: ExecutionHistoryItem[] = history?.items ?? [];
  const previousDisabled = offset <= 0 || loading;
  const nextDisabled =
    loading ||
    history === null ||
    history.has_more === false;
  const firstVisible =
    history && history.total > 0
      ? Math.min(history.offset + 1, history.total)
      : 0;
  const lastVisible =
    history && history.total > 0
      ? Math.min(history.offset + history.items.length, history.total)
      : 0;

  return (
    <section aria-label="Execution history" className="space-y-5">
      <Card>
        <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-end sm:justify-between">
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
          {history ? (
            <Badge variant="neutral">
              {history.total} {history.total === 1 ? "execution" : "executions"}
            </Badge>
          ) : null}
        </CardContent>
      </Card>

      {loading ? (
        <Card>
          <CardContent>
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-3 text-sm text-slate-600"
            >
              <span
                className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
                aria-hidden="true"
              />
              Loading execution history...
            </div>
          </CardContent>
        </Card>
      ) : null}

      {error ? (
        <Card>
          <CardContent>
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3"
            >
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
        ) : (
          <Card>
            <CardContent>
              <div
                role="status"
                className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-8 text-center"
              >
                <p className="text-sm font-semibold text-slate-700">
                  {statusFilter === "all"
                    ? "No execution history yet"
                    : "No executions match this filter"}
                </p>
                <p className="mt-1 text-xs leading-5 text-slate-500">
                  {statusFilter === "all"
                    ? "Completed and persisted execution runs will appear here."
                    : "Try All or choose another supported status."}
                </p>
              </div>
            </CardContent>
          </Card>
        )
      ) : null}

      {!loading && !error && history ? (
        <Card>
          <CardContent className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-slate-600" aria-live="polite">
              {history.total > 0
                ? `Showing ${firstVisible}-${lastVisible} of ${history.total}`
                : "Showing 0 executions"}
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
                onClick={handleNext}
              >
                Next
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </section>
  );
}
