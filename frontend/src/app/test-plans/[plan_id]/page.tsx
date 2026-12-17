"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { SavedTestPlanDetail } from "@/components/test-plans/SavedTestPlanDetail";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge, Button, Card, CardContent } from "@/components/ui";
import { getTestPlan, isApiError, type ApiError } from "@/lib/api";
import type {
  RegenerateBlockedTestsResponse,
  TestPlanDetail,
} from "@/lib/types/testpilot";
import {
  fetchRefreshedTestPlanDetail,
  mergeRegenerationResponse,
} from "@/components/test-plans/regeneration";

interface DetailError {
  title: string;
  message: string;
  status: number | null;
}

type DetailRequestState =
  | { planId: string; status: "loading" }
  | { planId: string; status: "success"; detail: TestPlanDetail }
  | { planId: string; status: "error"; error: DetailError };

function formatApiError(error: ApiError): DetailError {
  if (error.status === 404) {
    return {
      title: "Saved test plan not found",
      message: "No saved test plan matches this plan ID.",
      status: error.status,
    };
  }
  if (error.status === 422) {
    return {
      title: "Invalid plan identifier",
      message: "The plan ID is not in a supported format.",
      status: error.status,
    };
  }
  if (error.status === 503) {
    return {
      title: "Saved test plans unavailable",
      message:
        "PostgreSQL is not configured or the database is unavailable. Test plan details require a working PostgreSQL connection.",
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
  if (error.status !== null && error.status >= 500) {
    return {
      title: "Saved test plan unavailable",
      message: "The backend could not retrieve this test plan. Try again later.",
      status: error.status,
    };
  }

  return {
    title: "Saved test plan unavailable",
    message: "An unexpected error occurred while retrieving this test plan.",
    status: error.status,
  };
}

function formatDetailError(error: unknown): DetailError {
  return isApiError(error)
    ? formatApiError(error)
    : {
        title: "Saved test plan unavailable",
        message: "An unexpected error occurred while retrieving this test plan.",
        status: null,
      };
}

export default function SavedTestPlanDetailPage() {
  const params = useParams<{ plan_id: string }>();
  const planId =
    typeof params.plan_id === "string"
      ? params.plan_id
      : Array.isArray(params.plan_id)
        ? params.plan_id[0]
        : "";
  const [requestState, setRequestState] = useState<DetailRequestState>(() => ({
    planId,
    status: "loading",
  }));
  const [retryKey, setRetryKey] = useState(0);
  const [refreshingMetadata, setRefreshingMetadata] = useState(false);
  const [metadataRefreshError, setMetadataRefreshError] = useState<string | null>(
    null,
  );
  const mountedRef = useRef(true);
  const requestIdRef = useRef(0);
  const refreshIdRef = useRef(0);
  const activeControllerRef = useRef<AbortController | null>(null);
  const activeRefreshControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      refreshIdRef.current += 1;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      activeRefreshControllerRef.current?.abort();
      activeRefreshControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!planId) {
      return;
    }

    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    refreshIdRef.current += 1;
    activeControllerRef.current?.abort();
    activeControllerRef.current = controller;
    activeRefreshControllerRef.current?.abort();
    activeRefreshControllerRef.current = null;

    void getTestPlan(planId, { signal: controller.signal })
      .then((detail) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRefreshingMetadata(false);
        setMetadataRefreshError(null);
        setRequestState({ planId, status: "success", detail });
      })
      .catch((caught: unknown) => {
        if (
          !mountedRef.current ||
          requestIdRef.current !== requestId ||
          controller.signal.aborted
        ) {
          return;
        }
        setRefreshingMetadata(false);
        setMetadataRefreshError(null);
        setRequestState({
          planId,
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
  }, [planId, retryKey]);

  const missingPlanId = !planId;
  const currentRequest =
    requestState.planId === planId ? requestState : null;
  const loading =
    !missingPlanId &&
    (currentRequest === null || currentRequest.status === "loading");
  const detail =
    currentRequest?.status === "success" ? currentRequest.detail : null;
  const requestError =
    currentRequest?.status === "error" ? currentRequest.error : null;
  const error: DetailError | null = missingPlanId
    ? {
        title: "Saved test plan not found",
        message: "The plan ID is missing from the route.",
        status: 404,
      }
    : requestError;

  function handleRetry(): void {
    if (loading || missingPlanId) {
      return;
    }
    setRefreshingMetadata(false);
    setMetadataRefreshError(null);
    setRequestState({ planId, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  function refreshSavedDetail(
    baseDetail: TestPlanDetail,
    response: RegenerateBlockedTestsResponse | null,
  ): void {
    if (!planId) {
      return;
    }
    const loadRequestId = requestIdRef.current;
    const refreshId = refreshIdRef.current + 1;
    refreshIdRef.current = refreshId;
    activeRefreshControllerRef.current?.abort();
    const controller = new AbortController();
    activeRefreshControllerRef.current = controller;

    setRefreshingMetadata(true);
    setMetadataRefreshError(null);

    void fetchRefreshedTestPlanDetail(planId, baseDetail, response, (id) =>
      getTestPlan(id, { signal: controller.signal }),
    )
      .then((result) => {
        if (
          !mountedRef.current ||
          requestIdRef.current !== loadRequestId ||
          refreshIdRef.current !== refreshId ||
          controller.signal.aborted
        ) {
          return;
        }
        if (result.refreshed) {
          setRequestState((current) => {
            if (current.planId !== planId || current.status !== "success") {
              return current;
            }
            return { planId, status: "success", detail: result.detail };
          });
        } else {
          setMetadataRefreshError(
            "The plan was regenerated, but refreshed server timestamps could not be loaded.",
          );
        }
      })
      .catch(() => {
        // Ignore abort errors triggered on unmount or superseded loads.
      })
      .finally(() => {
        if (
          mountedRef.current &&
          refreshIdRef.current === refreshId &&
          activeRefreshControllerRef.current === controller
        ) {
          activeRefreshControllerRef.current = null;
          setRefreshingMetadata(false);
        }
      });
  }

  function handleRegenerationSuccess(
    response: RegenerateBlockedTestsResponse,
  ): void {
    if (requestState.planId !== planId || requestState.status !== "success") {
      return;
    }
    const currentDetail = requestState.detail;
    setRequestState((current) => {
      if (current.planId !== planId || current.status !== "success") {
        return current;
      }
      return {
        ...current,
        detail: mergeRegenerationResponse(current.detail, response),
      };
    });
    refreshSavedDetail(currentDetail, response);
  }

  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Test Plans", href: "/test-plans" },
          { label: "Test Plan Detail" },
        ]}
        title="Saved Test Plan"
        description="Read-only details for this saved test plan."
        badge={<Badge variant="accent">Persisted Plan</Badge>}
        actions={
          <Link
            href="/test-plans"
            className="inline-flex h-9 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            Back to Test Plans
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
              Loading saved test plan...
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
                <p className="text-sm font-semibold text-rose-900">{error.title}</p>
                {error.status !== null ? (
                  <Badge variant="danger">HTTP {error.status}</Badge>
                ) : null}
              </div>
              <p className="mt-1 text-xs leading-5 text-rose-800">
                {error.message}
              </p>
              {!missingPlanId ? (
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

      {!loading && !error && detail ? (
        <SavedTestPlanDetail
          detail={detail}
          refreshingMetadata={refreshingMetadata}
          metadataRefreshError={metadataRefreshError}
          onRetryMetadataRefresh={() => refreshSavedDetail(detail, null)}
          onRegenerationSuccess={handleRegenerationSuccess}
          onExecutionCompleted={() => refreshSavedDetail(detail, null)}
        />
      ) : null}
    </div>
  );
}
