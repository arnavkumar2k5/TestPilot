"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { SavedExplorationCard } from "@/components/explorations/SavedExplorationCard";
import {
  EXPLORATION_STATUS_FILTER_OPTIONS,
  EXPLORATIONS_PAGE_SIZE,
  buildListExplorationsQuery,
  formatExplorationListError,
  getExplorationPaginationState,
  parseExplorationStatusFilter,
  type ExplorationListError,
  type ExplorationStatusFilter,
} from "@/components/explorations/explorationsList";
import { Badge, Button, Card, CardContent } from "@/components/ui";
import { listExplorations } from "@/lib/api";
import type { PaginatedExplorationsResponse } from "@/lib/types/testpilot";

type ExplorationsRequestState =
  | { filterKey: string; offset: number; status: "loading" }
  | {
      filterKey: string;
      offset: number;
      status: "success";
      data: PaginatedExplorationsResponse;
    }
  | {
      filterKey: string;
      offset: number;
      status: "error";
      error: ExplorationListError;
    };

export function SavedExplorationListLoading() {
  return (
    <Card role="status" aria-live="polite">
      <CardContent className="flex items-center gap-3 py-6 text-sm text-slate-600">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600"
          aria-hidden="true"
        />
        Loading saved explorations...
      </CardContent>
    </Card>
  );
}

export function SavedExplorationList() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const rawProjectId = searchParams.get("project_id");
  const projectIdFilter = rawProjectId?.trim() || undefined;
  const initialStatusFromUrl = parseExplorationStatusFilter(
    searchParams.get("status"),
  );

  const [statusFilter, setStatusFilter] = useState<ExplorationStatusFilter>(
    initialStatusFromUrl,
  );
  const filterKey = `${projectIdFilter ?? ""}\u0000${statusFilter}`;

  const [requestState, setRequestState] = useState<ExplorationsRequestState>({
    filterKey,
    offset: 0,
    status: "loading",
  });
  const offset = requestState.filterKey === filterKey ? requestState.offset : 0;
  const isCurrentRequest =
    requestState.filterKey === filterKey && requestState.offset === offset;
  const currentRequestState: ExplorationsRequestState = isCurrentRequest
    ? requestState
    : { filterKey, offset, status: "loading" };

  const loading = currentRequestState.status === "loading";
  const data =
    currentRequestState.status === "success" ? currentRequestState.data : null;
  const error =
    currentRequestState.status === "error" ? currentRequestState.error : null;
  const currentOffset = data?.offset ?? offset;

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

    let query;
    try {
      query = buildListExplorationsQuery({
        projectId: projectIdFilter,
        status: statusFilter,
        limit: EXPLORATIONS_PAGE_SIZE,
        offset,
      });
    } catch (caught: unknown) {
      activeControllerRef.current = null;
      requestInFlightRef.current = false;
      if (mountedRef.current && requestIdRef.current === requestId) {
        queueMicrotask(() => {
          if (!mountedRef.current || requestIdRef.current !== requestId) {
            return;
          }
          setRequestState({
            filterKey,
            offset,
            status: "error",
            error: formatExplorationListError(caught),
          });
        });
      }
      return;
    }

    void listExplorations(query, { signal: controller.signal })
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          filterKey,
          offset,
          status: "success",
          data: response,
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
          error: formatExplorationListError(caught),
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

  function handleStatusChange(nextStatus: ExplorationStatusFilter): void {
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
      offset: Math.max(0, currentOffset - EXPLORATIONS_PAGE_SIZE),
      status: "loading",
    });
  }

  function handleNext(): void {
    if (
      loading ||
      requestInFlightRef.current ||
      data === null ||
      !data.has_more
    ) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      filterKey,
      offset: data.offset + EXPLORATIONS_PAGE_SIZE,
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

  const hasActiveFilter = Boolean(projectIdFilter) || statusFilter !== "all";
  const pagination = getExplorationPaginationState(
    data,
    currentOffset,
    loading,
  );

  return (
    <section aria-label="Saved explorations" className="space-y-5">
      <Card>
        <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-end sm:justify-between">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="exploration-status-filter"
                className="block text-xs font-semibold text-slate-700"
              >
                Status filter
              </label>
              <select
                id="exploration-status-filter"
                value={statusFilter}
                disabled={loading}
                onChange={(event) =>
                  handleStatusChange(
                    parseExplorationStatusFilter(event.target.value),
                  )
                }
                className="mt-1.5 min-w-40 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 shadow-xs focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20 disabled:cursor-not-allowed disabled:bg-slate-50"
              >
                {EXPLORATION_STATUS_FILTER_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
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

          {data ? (
            <Badge variant="neutral">
              {data.total} {data.total === 1 ? "exploration" : "explorations"}
            </Badge>
          ) : null}
        </CardContent>
      </Card>

      {loading && data === null ? <SavedExplorationListLoading /> : null}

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
              <p className="mt-1 text-sm leading-5 text-rose-800">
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

      {!loading && !error && data?.items.length === 0 && data.total === 0 ? (
        <Card role="status">
          <CardContent className="py-8 text-center">
            <h2 className="text-sm font-semibold text-slate-900">
              {hasActiveFilter
                ? "No matching saved explorations"
                : "No saved explorations yet"}
            </h2>
            <p className="mt-1 text-sm leading-5 text-slate-600">
              {hasActiveFilter
                ? "No saved explorations match the current filter criteria."
                : "Run a website exploration from Overview to save a snapshot here."}
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !error && data?.items.length === 0 && data.total > 0 ? (
        <Card role="status">
          <CardContent className="py-6 text-center">
            <p className="text-sm text-slate-700">
              There are no explorations on this page. Use Previous to view
              earlier explorations.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!error && data && data.items.length > 0 ? (
        <div className="space-y-4">
          {data.items.map((exploration) => (
            <SavedExplorationCard
              key={exploration.id}
              exploration={exploration}
            />
          ))}
        </div>
      ) : null}

      <Card>
        <CardContent className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p aria-live="polite" className="text-xs text-slate-600">
            {pagination.summaryText}
          </p>
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handlePrevious}
              disabled={pagination.previousDisabled}
            >
              Previous
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleNext}
              disabled={pagination.nextDisabled}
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
