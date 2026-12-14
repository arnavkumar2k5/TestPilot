"use client";

import { useEffect, useRef, useState } from "react";

import { ProjectCard } from "@/components/projects/ProjectCard";
import {
  PROJECTS_PAGE_SIZE,
  buildListProjectsQuery,
  formatEntityCount,
  formatProjectListError,
  getProjectPaginationState,
  type ProjectListError,
} from "@/components/projects/projectsList";
import { Badge, Button, Card, CardContent } from "@/components/ui";
import { listProjects } from "@/lib/api";
import type { PaginatedProjectsResponse } from "@/lib/types/testpilot";

type ProjectsRequestState =
  | { offset: number; status: "loading" }
  | { offset: number; status: "success"; data: PaginatedProjectsResponse }
  | { offset: number; status: "error"; error: ProjectListError };

export function ProjectListLoading() {
  return (
    <Card role="status" aria-live="polite">
      <CardContent className="flex items-center gap-3 py-6 text-sm text-slate-600">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600"
          aria-hidden="true"
        />
        Loading saved projects...
      </CardContent>
    </Card>
  );
}

export function ProjectList() {
  const [requestState, setRequestState] = useState<ProjectsRequestState>({
    offset: 0,
    status: "loading",
  });
  const offset = requestState.offset;
  const loading = requestState.status === "loading";
  const data = requestState.status === "success" ? requestState.data : null;
  const error = requestState.status === "error" ? requestState.error : null;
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
      query = buildListProjectsQuery({
        limit: PROJECTS_PAGE_SIZE,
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
            offset,
            status: "error",
            error: formatProjectListError(caught),
          });
        });
      }
      return;
    }

    void listProjects(query, { signal: controller.signal })
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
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
          offset,
          status: "error",
          error: formatProjectListError(caught),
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
  }, [offset, retryKey]);

  function handlePrevious(): void {
    if (loading || requestInFlightRef.current || currentOffset <= 0) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({
      offset: Math.max(0, currentOffset - PROJECTS_PAGE_SIZE),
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
      offset: data.offset + PROJECTS_PAGE_SIZE,
      status: "loading",
    });
  }

  function handleRetry(): void {
    if (loading || requestInFlightRef.current) {
      return;
    }
    requestInFlightRef.current = true;
    setRequestState({ offset, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  const pagination = getProjectPaginationState(data, currentOffset, loading);

  return (
    <section aria-label="Saved projects" className="space-y-5">
      <Card>
        <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-xs leading-5 text-slate-600">
            Projects represent unique website origins automatically tracked when
            explorations or test plans are persisted to PostgreSQL.
          </p>
          {data ? (
            <Badge variant="neutral" className="shrink-0">
              {formatEntityCount(data.total, "project")}
            </Badge>
          ) : null}
        </CardContent>
      </Card>

      {loading && data === null ? <ProjectListLoading /> : null}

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
              No saved projects yet
            </h2>
            <p className="mt-1 text-sm leading-5 text-slate-600">
              Website origins appear automatically once an exploration or test
              plan is saved to PostgreSQL.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !error && data?.items.length === 0 && data.total > 0 ? (
        <Card role="status">
          <CardContent className="py-6 text-center">
            <p className="text-sm text-slate-700">
              There are no projects on this page. Use Previous to view earlier
              projects.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!error && data && data.items.length > 0 ? (
        <div className="space-y-4">
          {data.items.map((project) => (
            <ProjectCard key={project.id} project={project} />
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
