"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ExecutionHistoryRow } from "@/components/execution-history/ExecutionHistoryRow";
import { SavedExplorationCard } from "@/components/explorations/SavedExplorationCard";
import {
  PROJECT_SECTION_PAGE_SIZE,
  buildFilteredListHref,
  buildProjectSectionPaginationQuery,
  formatProjectSectionError,
  getProjectSectionPaginationState,
  type ProjectDetailError,
  type ProjectSectionKind,
} from "@/components/projects/projectDetail";
import {
  formatEntityCount,
  formatProjectDate,
  formatProjectName,
  formatProjectOrigin,
} from "@/components/projects/projectsList";
import { SavedTestPlanCard } from "@/components/test-plans/SavedTestPlanList";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import {
  listExecutions,
  listProjectExplorations,
  listTestPlans,
} from "@/lib/api";
import type {
  ExecutionHistoryItem,
  ExplorationSummaryItem,
  PaginatedResponse,
  ProjectDetail,
  TestPlanSummaryItem,
} from "@/lib/types/testpilot";

export interface ProjectDetailViewProps {
  project: ProjectDetail;
}

type SectionRequestState<TItem> =
  | { projectId: string; offset: number; status: "loading" }
  | {
      projectId: string;
      offset: number;
      status: "success";
      data: PaginatedResponse<TItem>;
    }
  | {
      projectId: string;
      offset: number;
      status: "error";
      error: ProjectDetailError;
    };

interface ProjectResourceSectionProps<TItem> {
  projectId: string;
  section: ProjectSectionKind;
  title: string;
  description: string;
  viewAllLabel: string;
  emptyTitle: string;
  emptyDescription: string;
  fetcher: (
    params: { projectId: string; limit: number; offset: number },
    signal: AbortSignal,
  ) => Promise<PaginatedResponse<TItem>>;
  getItemKey: (item: TItem) => string;
  renderItem: (item: TItem) => ReactNode;
}

function ProjectResourceSection<TItem>({
  projectId,
  section,
  title,
  description,
  viewAllLabel,
  emptyTitle,
  emptyDescription,
  fetcher,
  getItemKey,
  renderItem,
}: ProjectResourceSectionProps<TItem>) {
  const [requestState, setRequestState] = useState<SectionRequestState<TItem>>(
    () => ({
      projectId,
      offset: 0,
      status: "loading",
    }),
  );
  const offset = requestState.projectId === projectId ? requestState.offset : 0;
  const isCurrentRequest =
    requestState.projectId === projectId && requestState.offset === offset;
  const currentState: SectionRequestState<TItem> = isCurrentRequest
    ? requestState
    : { projectId, offset, status: "loading" };

  const loading = currentState.status === "loading";
  const data = currentState.status === "success" ? currentState.data : null;
  const error = currentState.status === "error" ? currentState.error : null;
  const currentOffset = data?.offset ?? offset;

  const [retryKey, setRetryKey] = useState(0);
  const mountedRef = useRef(true);
  const requestIdRef = useRef(0);
  const requestInFlightRef = useRef(false);
  const activeControllerRef = useRef<AbortController | null>(null);
  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  }, [fetcher]);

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
      query = buildProjectSectionPaginationQuery(
        projectId,
        offset,
        PROJECT_SECTION_PAGE_SIZE,
      );
    } catch (caught: unknown) {
      activeControllerRef.current = null;
      requestInFlightRef.current = false;
      queueMicrotask(() => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          projectId,
          offset,
          status: "error",
          error: formatProjectSectionError(section, caught),
        });
      });
      return;
    }

    void fetcherRef
      .current(query, controller.signal)
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          projectId,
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
          projectId,
          offset,
          status: "error",
          error: formatProjectSectionError(section, caught),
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
  }, [offset, projectId, retryKey, section]);

  function handlePrevious(): void {
    if (loading || requestInFlightRef.current || currentOffset <= 0) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      projectId,
      offset: Math.max(0, currentOffset - PROJECT_SECTION_PAGE_SIZE),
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
      projectId,
      offset: data.offset + PROJECT_SECTION_PAGE_SIZE,
      status: "loading",
    });
  }

  function handleRetry(): void {
    if (loading || requestInFlightRef.current) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({ projectId, offset, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  const pagination = getProjectSectionPaginationState(
    data,
    currentOffset,
    loading,
    section,
  );
  const viewAllHref = buildFilteredListHref(section, projectId);

  return (
    <Card aria-label={title}>
      <CardHeader className="flex-col gap-3 sm:flex-row sm:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">{title}</CardTitle>
            {data ? <Badge variant="neutral">{data.total}</Badge> : null}
          </div>
          <CardDescription>{description}</CardDescription>
        </div>

        <Link
          href={viewAllHref}
          className="inline-flex h-8 shrink-0 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          {viewAllLabel}
        </Link>
      </CardHeader>

      <CardContent className="space-y-4">
        {loading && data === null ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-4 text-xs text-slate-600"
          >
            <span
              className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
              aria-hidden="true"
            />
            {pagination.summaryText}
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            className="flex flex-col gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
          >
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
              size="sm"
              onClick={handleRetry}
              disabled={loading}
            >
              Try again
            </Button>
          </div>
        ) : null}

        {!loading && !error && data?.items.length === 0 && data.total === 0 ? (
          <div
            role="status"
            className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center"
          >
            <p className="text-sm font-medium text-slate-800">{emptyTitle}</p>
            <p className="mt-1 text-xs leading-5 text-slate-500">
              {emptyDescription}
            </p>
          </div>
        ) : null}

        {!loading && !error && data?.items.length === 0 && data.total > 0 ? (
          <div
            role="status"
            className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-4 text-center text-xs text-slate-700"
          >
            No items on this page. Use Previous to view earlier records.
          </div>
        ) : null}

        {!error && data && data.items.length > 0 ? (
          <div className="space-y-3">
            {data.items.map((item) => (
              <div key={getItemKey(item)}>{renderItem(item)}</div>
            ))}
          </div>
        ) : null}

        <div className="flex flex-col gap-3 border-t border-slate-100 pt-3 sm:flex-row sm:items-center sm:justify-between">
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
        </div>
      </CardContent>
    </Card>
  );
}

export function ProjectDetailView({ project }: ProjectDetailViewProps) {
  const displayName = formatProjectName(project.name, project.hostname);
  const origin = formatProjectOrigin(project);

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row sm:items-start">
          <div className="min-w-0 flex-1">
            <CardTitle className="break-words text-base">
              {displayName}
            </CardTitle>
            <CardDescription className="mt-1 break-all font-mono text-slate-600">
              {origin}
            </CardDescription>
          </div>

          <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
            <Badge variant="accent">
              {formatEntityCount(project.explorations_count, "exploration")}
            </Badge>
            <Badge variant="neutral">
              {formatEntityCount(project.test_plans_count, "test plan")}
            </Badge>
            <Badge variant="neutral">
              {formatEntityCount(project.executions_count, "execution")}
            </Badge>
          </div>
        </CardHeader>

        <CardContent>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Base URL
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {project.base_url.trim() || origin}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Hostname
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {project.hostname.trim() || "Not available"}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Project ID
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {project.id}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Created
              </dt>
              <dd className="mt-1 text-sm text-slate-900">
                {formatProjectDate(project.created_at)}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Updated
              </dt>
              <dd className="mt-1 text-sm text-slate-900">
                {formatProjectDate(project.updated_at)}
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>

      <ProjectResourceSection<ExplorationSummaryItem>
        projectId={project.id}
        section="explorations"
        title="Explorations"
        description="Read-only TinyFish and DOM inspection snapshots saved under this project."
        viewAllLabel="View All Explorations"
        emptyTitle="No explorations for this project yet"
        emptyDescription="Saved website explorations matching this origin will appear here."
        fetcher={(params, signal) =>
          listProjectExplorations(
            params.projectId,
            { limit: params.limit, offset: params.offset },
            { signal },
          )
        }
        getItemKey={(item) => item.id}
        renderItem={(exploration) => (
          <SavedExplorationCard exploration={exploration} />
        )}
      />

      <ProjectResourceSection<TestPlanSummaryItem>
        projectId={project.id}
        section="test_plans"
        title="Test Plans"
        description="Gemini-generated test plans linked to this project origin."
        viewAllLabel="View All Test Plans"
        emptyTitle="No test plans for this project yet"
        emptyDescription="Generated test plans for this origin will appear here."
        fetcher={(params, signal) =>
          listTestPlans(
            {
              project_id: params.projectId,
              limit: params.limit,
              offset: params.offset,
            },
            { signal },
          )
        }
        getItemKey={(item) => item.id}
        renderItem={(plan) => <SavedTestPlanCard plan={plan} />}
      />

      <ProjectResourceSection<ExecutionHistoryItem>
        projectId={project.id}
        section="executions"
        title="Executions"
        description="Deterministic Playwright execution runs recorded for this project."
        viewAllLabel="View All Executions"
        emptyTitle="No executions for this project yet"
        emptyDescription="Completed Playwright test runs for this origin will appear here."
        fetcher={(params, signal) =>
          listExecutions(
            {
              project_id: params.projectId,
              limit: params.limit,
              offset: params.offset,
            },
            { signal },
          )
        }
        getItemKey={(item) => item.id}
        renderItem={(execution) => (
          <ExecutionHistoryRow execution={execution} />
        )}
      />
    </div>
  );
}
