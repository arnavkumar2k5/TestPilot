"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { PageHeader } from "@/components/layout/PageHeader";
import { ProjectDetailView } from "@/components/projects/ProjectDetailView";
import {
  formatProjectDetailError,
  type ProjectDetailError,
} from "@/components/projects/projectDetail";
import { isValidProjectId } from "@/components/projects/projectsList";
import { Badge, Button, Card, CardContent } from "@/components/ui";
import { getProject } from "@/lib/api";
import type { ProjectDetail } from "@/lib/types/testpilot";

type ProjectDetailRequestState =
  | { param: string; status: "loading" }
  | { param: string; status: "success"; project: ProjectDetail }
  | { param: string; status: "error"; error: ProjectDetailError };

export default function ProjectDetailPage() {
  const params = useParams<{ project_id: string }>();
  const rawProjectParam =
    typeof params.project_id === "string"
      ? params.project_id
      : Array.isArray(params.project_id)
        ? (params.project_id[0] ?? "")
        : "";
  const projectId = rawProjectParam.trim();
  const hasValidUuid = Boolean(projectId) && isValidProjectId(projectId);

  const [requestState, setRequestState] = useState<ProjectDetailRequestState>(
    () => ({
      param: projectId,
      status: "loading",
    }),
  );
  const [retryKey, setRetryKey] = useState(0);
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
    if (!hasValidUuid) {
      return;
    }

    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    activeControllerRef.current?.abort();
    activeControllerRef.current = controller;

    void getProject(projectId, { signal: controller.signal })
      .then((project) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          param: projectId,
          status: "success",
          project,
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
          param: projectId,
          status: "error",
          error: formatProjectDetailError(caught),
        });
      })
      .finally(() => {
        if (
          mountedRef.current &&
          requestIdRef.current === requestId &&
          activeControllerRef.current === controller
        ) {
          activeControllerRef.current = null;
        }
      });

    return () => {
      controller.abort();
      if (activeControllerRef.current === controller) {
        activeControllerRef.current = null;
      }
    };
  }, [hasValidUuid, projectId, retryKey]);

  const currentRequest =
    requestState.param === projectId ? requestState : null;
  const loading =
    hasValidUuid &&
    (currentRequest === null || currentRequest.status === "loading");
  const project =
    hasValidUuid && currentRequest?.status === "success"
      ? currentRequest.project
      : null;
  const error: ProjectDetailError | null = !hasValidUuid
    ? formatProjectDetailError(new RangeError("project_id must be a valid UUID."))
    : currentRequest?.status === "error"
      ? currentRequest.error
      : null;

  function handleRetry(): void {
    if (loading || !hasValidUuid) {
      return;
    }
    setRequestState({ param: projectId, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Projects", href: "/projects" },
          { label: "Detail" },
        ]}
        title="Project Workspace"
        description="Inspect tracked origin metadata and browse related explorations, test plans, and Playwright executions."
        badge={<Badge variant="accent">Project Overview</Badge>}
        actions={
          <Link
            href="/projects"
            className="inline-flex h-9 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            Back to Projects
          </Link>
        }
      />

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
              Loading project workspace...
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
              {hasValidUuid ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="mt-3"
                  onClick={handleRetry}
                  disabled={loading}
                >
                  Retry
                </Button>
              ) : null}
            </div>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !error && project ? (
        <ProjectDetailView project={project} />
      ) : null}
    </div>
  );
}
