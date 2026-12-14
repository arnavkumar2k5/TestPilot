"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import {
  deriveLinkedTestPlanState,
  formatExplorationDetailError,
  type ExplorationDetailError,
} from "@/components/explorations/explorationDetail";
import { SavedExplorationDetail } from "@/components/explorations/SavedExplorationDetail";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge, Button, Card, CardContent } from "@/components/ui";
import { getExploration, listTestPlans } from "@/lib/api";
import type {
  ExplorationDetail,
  PaginatedTestPlansResponse,
} from "@/lib/types/testpilot";

type ExplorationDetailRequestState =
  | { param: string; status: "loading" }
  | { param: string; status: "success"; detail: ExplorationDetail }
  | { param: string; status: "error"; error: ExplorationDetailError };

interface LinkedPlanLookupState {
  explorationId: string;
  loading: boolean;
  response: PaginatedTestPlansResponse | null;
  error: unknown;
  postGenerationRefreshFailed: boolean;
}

export default function SavedExplorationDetailPage() {
  const params = useParams<{ exploration_id: string }>();
  const rawExplorationParam =
    typeof params.exploration_id === "string"
      ? params.exploration_id
      : Array.isArray(params.exploration_id)
        ? (params.exploration_id[0] ?? "")
        : "";
  const explorationParam = rawExplorationParam.trim();

  const [requestState, setRequestState] =
    useState<ExplorationDetailRequestState>(() => ({
      param: explorationParam,
      status: "loading",
    }));
  const [retryKey, setRetryKey] = useState(0);

  const [linkedLookupState, setLinkedLookupState] =
    useState<LinkedPlanLookupState>({
      explorationId: "",
      loading: false,
      response: null,
      error: null,
      postGenerationRefreshFailed: false,
    });
  const [linkedPlanRefreshKey, setLinkedPlanRefreshKey] = useState(0);

  const mountedRef = useRef(true);
  const requestIdRef = useRef(0);
  const activeControllerRef = useRef<AbortController | null>(null);
  const linkedRequestIdRef = useRef(0);
  const activeLinkedControllerRef = useRef<AbortController | null>(null);
  const postGenerationRefreshPendingRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      linkedRequestIdRef.current += 1;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      activeLinkedControllerRef.current?.abort();
      activeLinkedControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!explorationParam) {
      return;
    }

    const controller = new AbortController();
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    activeControllerRef.current?.abort();
    activeControllerRef.current = controller;

    void getExploration(explorationParam, { signal: controller.signal })
      .then((detail) => {
        if (!mountedRef.current || requestIdRef.current !== requestId) {
          return;
        }
        setRequestState({
          param: explorationParam,
          status: "success",
          detail,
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
          param: explorationParam,
          status: "error",
          error: formatExplorationDetailError(caught),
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
  }, [explorationParam, retryKey]);

  const missingParam = !explorationParam;
  const currentRequest =
    requestState.param === explorationParam ? requestState : null;
  const loading =
    !missingParam &&
    (currentRequest === null || currentRequest.status === "loading");
  const detail =
    currentRequest?.status === "success" ? currentRequest.detail : null;
  const requestError =
    currentRequest?.status === "error" ? currentRequest.error : null;
  const error: ExplorationDetailError | null = missingParam
    ? {
        title: "Saved exploration not found",
        message: "The exploration identifier is missing from the route.",
        status: 404,
        category: null,
      }
    : requestError;

  const resolvedExplorationId = detail?.exploration_id ?? "";

  useEffect(() => {
    if (!resolvedExplorationId) {
      return;
    }

    const controller = new AbortController();
    const lookupRequestId = linkedRequestIdRef.current + 1;
    linkedRequestIdRef.current = lookupRequestId;
    activeLinkedControllerRef.current?.abort();
    activeLinkedControllerRef.current = controller;
    const isPostGeneration = postGenerationRefreshPendingRef.current;

    void listTestPlans(
      { exploration_id: resolvedExplorationId, limit: 1 },
      { signal: controller.signal },
    )
      .then((response) => {
        if (
          !mountedRef.current ||
          linkedRequestIdRef.current !== lookupRequestId
        ) {
          return;
        }
        postGenerationRefreshPendingRef.current = false;
        setLinkedLookupState({
          explorationId: resolvedExplorationId,
          loading: false,
          response,
          error: null,
          postGenerationRefreshFailed: false,
        });
      })
      .catch((caught: unknown) => {
        if (
          !mountedRef.current ||
          linkedRequestIdRef.current !== lookupRequestId ||
          controller.signal.aborted
        ) {
          return;
        }
        postGenerationRefreshPendingRef.current = false;
        setLinkedLookupState({
          explorationId: resolvedExplorationId,
          loading: false,
          response: null,
          error: caught,
          postGenerationRefreshFailed: isPostGeneration,
        });
      })
      .finally(() => {
        if (
          mountedRef.current &&
          linkedRequestIdRef.current === lookupRequestId &&
          activeLinkedControllerRef.current === controller
        ) {
          activeLinkedControllerRef.current = null;
        }
      });

    return () => {
      controller.abort();
      if (activeLinkedControllerRef.current === controller) {
        activeLinkedControllerRef.current = null;
      }
    };
  }, [linkedPlanRefreshKey, resolvedExplorationId]);

  function handleRetry(): void {
    if (loading || missingParam) {
      return;
    }
    postGenerationRefreshPendingRef.current = false;
    setRequestState({ param: explorationParam, status: "loading" });
    setRetryKey((current) => current + 1);
  }

  function triggerLinkedPlanRefresh(fromPostGeneration: boolean): void {
    if (!resolvedExplorationId) {
      return;
    }
    postGenerationRefreshPendingRef.current = fromPostGeneration;
    setLinkedLookupState({
      explorationId: resolvedExplorationId,
      loading: true,
      response: null,
      error: null,
      postGenerationRefreshFailed: false,
    });
    setLinkedPlanRefreshKey((current) => current + 1);
  }

  const linkedPlanState =
    !resolvedExplorationId ||
    linkedLookupState.explorationId !== resolvedExplorationId ||
    linkedLookupState.loading
      ? deriveLinkedTestPlanState({ loading: true })
      : deriveLinkedTestPlanState({
          loading: false,
          response: linkedLookupState.response,
          error: linkedLookupState.error,
        });

  const postGenerationRefreshFailed =
    Boolean(resolvedExplorationId) &&
    linkedLookupState.explorationId === resolvedExplorationId &&
    linkedLookupState.postGenerationRefreshFailed;

  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Explorations", href: "/explorations" },
          { label: "Detail" },
        ]}
        title="Saved Exploration Detail"
        description="Inspect persisted DOM evidence and generate or update a test plan without rerunning TinyFish."
        badge={<Badge variant="accent">Persisted Snapshot</Badge>}
        actions={
          <Link
            href="/explorations"
            className="inline-flex h-9 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            Back to Explorations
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
              Loading saved exploration...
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
              {!missingParam ? (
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
        <SavedExplorationDetail
          detail={detail}
          linkedPlanState={linkedPlanState}
          postGenerationRefreshFailed={postGenerationRefreshFailed}
          onRefreshLinkedPlan={() => triggerLinkedPlanRefresh(false)}
          onPlanGenerated={() => triggerLinkedPlanRefresh(true)}
        />
      ) : null}
    </div>
  );
}
