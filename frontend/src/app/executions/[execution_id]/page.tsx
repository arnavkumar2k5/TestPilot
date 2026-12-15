"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ExplorationExecutionResults } from "@/components/exploration/ExplorationExecutionResults";
import { FailureScreenshotPreview } from "@/components/exploration/FailureScreenshotPreview";
import {
  formatEvidenceFileSize,
  isEvidenceDisplayedInTestResults,
  resolveEvidenceScreenshotUrl,
} from "@/components/exploration/executionEvidence";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import { getExecution, isApiError } from "@/lib/api";
import type {
  EvidenceMetadataItem,
  ExecutionDetail,
} from "@/lib/types/testpilot";

interface DetailError {
  title: string;
  message: string;
  status: number | null;
}

type DetailRequestState =
  | { executionId: string; status: "loading" }
  | { executionId: string; status: "success"; detail: ExecutionDetail }
  | { executionId: string; status: "error"; error: DetailError };

function formatDetailError(error: unknown): DetailError {
  if (isApiError(error)) {
    if (error.status === 404) {
      return {
        title: "Execution not found",
        message:
          "No persisted execution matches this execution ID.",
        status: error.status,
      };
    }
    if (error.status === 503) {
      return {
        title: "Execution history unavailable",
        message:
          "PostgreSQL is not configured or execution history is unavailable.",
        status: error.status,
      };
    }
    if (error.category === "timeout_error") {
      return {
        title: "Execution request timed out",
        message:
          "The execution detail request took too long. Try again later.",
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
    if (error.status !== null && error.status >= 500) {
      return {
        title: "Execution history unavailable",
        message:
          "The backend could not retrieve this execution. Try again later.",
        status: error.status,
      };
    }
  }

  return {
    title: "Execution detail unavailable",
    message:
      "An unexpected error occurred while retrieving this execution.",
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

function EvidenceCard({
  executionId,
  evidence,
  alreadyPreviewedInResults,
}: {
  executionId: string;
  evidence: EvidenceMetadataItem;
  alreadyPreviewedInResults: boolean;
}) {
  const screenshotUrl = resolveEvidenceScreenshotUrl(executionId, evidence, {
    persisted: true,
  });
  const isFailureScreenshot = evidence.evidence_type === "failure_screenshot";

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{evidence.evidence_type}</CardTitle>
          <CardDescription>
            Provenance: {evidence.provenance}
          </CardDescription>
        </div>
        {evidence.mime_type ? (
          <Badge variant="neutral">{evidence.mime_type}</Badge>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid gap-3 text-xs sm:grid-cols-2">
          <div>
            <dt className="font-semibold text-slate-600">Test ID</dt>
            <dd className="mt-1 font-mono text-slate-800">
              {evidence.test_id ?? "Not associated"}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-600">Page URL</dt>
            <dd className="mt-1 break-all font-mono text-slate-800">
              {evidence.page_url ?? "Not returned"}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-600">File size</dt>
            <dd className="mt-1 text-slate-800">
              {formatEvidenceFileSize(evidence.file_size_bytes)}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-600">Created</dt>
            <dd className="mt-1 text-slate-800">
              {formatDate(evidence.created_at)}
            </dd>
          </div>
        </dl>

        {isFailureScreenshot ? (
          screenshotUrl ? (
            alreadyPreviewedInResults ? (
              <p className="text-xs text-slate-600">
                Screenshot preview is shown in the matching test result card
                above.
              </p>
            ) : (
              <FailureScreenshotPreview
                src={screenshotUrl}
                alt={
                  evidence.test_id
                    ? `Failure screenshot for ${evidence.test_id}`
                    : "Execution failure screenshot"
                }
                caption={
                  evidence.test_id
                    ? `Failure screenshot for ${evidence.test_id}`
                    : "Failure screenshot"
                }
                fileSizeBytes={evidence.file_size_bytes}
              />
            )
          ) : (
            <p className="text-xs text-slate-600">
              Screenshot preview is unavailable for this evidence record.
            </p>
          )
        ) : null}
      </CardContent>
    </Card>
  );
}

export default function ExecutionDetailPage() {
  const params = useParams<{ execution_id: string }>();
  const executionId =
    typeof params.execution_id === "string"
      ? params.execution_id
      : Array.isArray(params.execution_id)
        ? params.execution_id[0]
        : "";
  const [requestState, setRequestState] = useState<DetailRequestState>(() => ({
    executionId,
    status: "loading",
  }));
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
    if (!executionId) {
      return;
    }

    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    activeControllerRef.current?.abort();
    activeControllerRef.current = controller;

    void getExecution(executionId, { signal: controller.signal })
      .then((response) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          executionId,
          status: "success",
          detail: response,
        });
      })
      .catch((caught: unknown) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          executionId,
          status: "error",
          error: formatDetailError(caught),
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
  }, [executionId]);

  const missingExecutionId = !executionId;
  const currentRequest =
    requestState.executionId === executionId ? requestState : null;
  const loading =
    !missingExecutionId &&
    (currentRequest === null || currentRequest.status === "loading");
  const detail =
    currentRequest?.status === "success" ? currentRequest.detail : null;
  const error =
    currentRequest?.status === "error" ? currentRequest.error : null;
  const missingIdError: DetailError = {
    title: "Execution not found",
    message: "The execution ID is missing from the route.",
    status: 404,
  };
  const displayedError = missingExecutionId ? missingIdError : error;

  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Executions", href: "/executions" },
          { label: detail?.execution_id ?? "Execution detail" },
        ]}
        title="Execution Detail"
        description="Complete persisted Playwright execution results and evidence metadata."
        actions={
          <Link
            href="/executions"
            className="inline-flex h-9 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            Back to History
          </Link>
        }
      />

      {loading && !missingExecutionId ? (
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
              Loading execution details...
            </div>
          </CardContent>
        </Card>
      ) : null}

      {displayedError ? (
        <Card>
          <CardContent>
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold text-rose-900">
                  {displayedError.title}
                </p>
                {displayedError.status !== null ? (
                  <Badge variant="danger">HTTP {displayedError.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-xs leading-5 text-rose-800">
                {displayedError.message}
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-3"
                onClick={() => window.location.reload()}
              >
                Retry
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {!loading && !displayedError && detail ? (
        <div className="space-y-5">
          <ExplorationExecutionResults
            summary={detail.summary}
            evidence={detail.evidence}
            persistenceWarning={false}
          />

          {detail.evidence.length > 0 ? (
            <section aria-labelledby="execution-evidence-heading" className="space-y-3">
              <h2
                id="execution-evidence-heading"
                className="text-sm font-semibold text-slate-900"
              >
                Evidence metadata
              </h2>
              {detail.evidence.map((evidence) => (
                <EvidenceCard
                  key={evidence.id}
                  executionId={detail.execution_id}
                  evidence={evidence}
                  alreadyPreviewedInResults={isEvidenceDisplayedInTestResults(
                    detail.execution_id,
                    detail.summary,
                    evidence,
                  )}
                />
              ))}
            </section>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
