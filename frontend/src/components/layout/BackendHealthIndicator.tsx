"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { RefreshIcon } from "@/components/layout/Icons";
import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import { getHealth, isApiError } from "@/lib/api";
import type { HealthResponse } from "@/lib/types/testpilot";

export type BackendConnectionState = "checking" | "online" | "degraded" | "offline";
export type IntegrationsState = "unknown" | "ready" | "partial" | "not_configured";

const POLL_INTERVAL_MS = 30_000;

interface HealthSnapshot {
  apiState: BackendConnectionState;
  health: HealthResponse | null;
  detail: string;
}

function classifyApiHealth(data: HealthResponse): HealthSnapshot {
  const statusOk = data.status.toLowerCase() === "ok";
  if (!statusOk) {
    return {
      apiState: "degraded",
      health: data,
      detail: `Backend API responded with status: ${data.status}`,
    };
  }

  return {
    apiState: "online",
    health: data,
    detail: `Backend API v${data.version} reachable`,
  };
}

function classifyIntegrations(health: HealthResponse | null): {
  state: IntegrationsState;
  label: string;
  variant: BadgeVariant;
  detail: string;
} {
  if (!health) {
    return {
      state: "unknown",
      label: "Integrations: Unknown",
      variant: "neutral",
      detail: "Integration status unavailable while API is offline or checking",
    };
  }

  const configuredCount =
    Number(health.gemini_configured) + Number(health.tinyfish_configured);

  if (configuredCount === 2) {
    return {
      state: "ready",
      label: "Integrations: Ready",
      variant: "success",
      detail: "TinyFish and Gemini integrations configured",
    };
  }

  if (configuredCount === 1) {
    const missing = health.gemini_configured ? "TinyFish" : "Gemini";
    return {
      state: "partial",
      label: "Integrations: Partial",
      variant: "warning",
      detail: `${missing} integration is not configured`,
    };
  }

  return {
    state: "not_configured",
    label: "Integrations: Not Configured",
    variant: "warning",
    detail: "TinyFish and Gemini integrations are not configured",
  };
}

const API_STATE_DISPLAY: Record<
  BackendConnectionState,
  { label: string; variant: BadgeVariant }
> = {
  checking: { label: "API: Checking", variant: "neutral" },
  online: { label: "API: Online", variant: "success" },
  degraded: { label: "API: Degraded", variant: "warning" },
  offline: { label: "API: Offline", variant: "danger" },
};

export interface BackendHealthIndicatorProps {
  pollIntervalMs?: number;
}

export function BackendHealthIndicator({
  pollIntervalMs = POLL_INTERVAL_MS,
}: BackendHealthIndicatorProps) {
  const [snapshot, setSnapshot] = useState<HealthSnapshot>({
    apiState: "checking",
    health: null,
    detail: "Checking backend API connectivity",
  });
  const [isRefreshing, setIsRefreshing] = useState(false);

  const mountedRef = useRef(true);
  const inFlightControllerRef = useRef<AbortController | null>(null);

  const performHealthCheck = useCallback(async () => {
    inFlightControllerRef.current?.abort();
    const controller = new AbortController();
    inFlightControllerRef.current = controller;

    try {
      const data = await getHealth({ signal: controller.signal });
      if (!mountedRef.current || controller.signal.aborted || inFlightControllerRef.current !== controller) {
        return;
      }
      setSnapshot(classifyApiHealth(data));
    } catch (error: unknown) {
      if (
        !mountedRef.current ||
        controller.signal.aborted ||
        inFlightControllerRef.current !== controller ||
        (isApiError(error) && error.category === "aborted")
      ) {
        return;
      }
      const message = isApiError(error)
        ? error.message
        : "Unable to reach backend /health endpoint.";
      setSnapshot({
        apiState: "offline",
        health: null,
        detail: message,
      });
    } finally {
      // Only the currently active request may clear the ref and loading indicator.
      if (inFlightControllerRef.current === controller) {
        inFlightControllerRef.current = null;
        if (mountedRef.current) {
          setIsRefreshing(false);
        }
      }
    }
  }, []);

  const handleManualRefresh = useCallback(() => {
    setIsRefreshing(true);
    void performHealthCheck();
  }, [performHealthCheck]);

  useEffect(() => {
    mountedRef.current = true;
    const initialTimerId = setTimeout(() => {
      void performHealthCheck();
    }, 0);

    const intervalId = setInterval(() => {
      void performHealthCheck();
    }, pollIntervalMs);

    return () => {
      mountedRef.current = false;
      clearTimeout(initialTimerId);
      clearInterval(intervalId);
      inFlightControllerRef.current?.abort();
      inFlightControllerRef.current = null;
    };
  }, [pollIntervalMs, performHealthCheck]);

  const apiMeta = API_STATE_DISPLAY[snapshot.apiState];
  const dbConfigured = snapshot.health?.database_configured;
  const dbBadgeVariant: BadgeVariant =
    dbConfigured === true ? "info" : dbConfigured === false ? "warning" : "neutral";
  const dbLabel =
    dbConfigured === true
      ? "DB: Configured"
      : dbConfigured === false
        ? "DB: Not Configured"
        : "DB: Unknown";
  const integrations = classifyIntegrations(snapshot.health);

  return (
    <div className="flex flex-wrap items-center gap-2">
      <div
        role="status"
        aria-live="polite"
        className="flex flex-wrap items-center gap-1.5"
      >
        <Badge variant={apiMeta.variant} dot title={snapshot.detail}>
          {apiMeta.label}
        </Badge>
        <Badge variant={dbBadgeVariant}>{dbLabel}</Badge>
        <Badge variant={integrations.variant} title={integrations.detail}>
          {integrations.label}
        </Badge>
      </div>

      <button
        type="button"
        onClick={handleManualRefresh}
        disabled={isRefreshing}
        aria-label="Refresh backend health status"
        title="Refresh backend health status"
        className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition-colors hover:bg-slate-50 hover:text-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
      >
        <RefreshIcon
          className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
          aria-hidden="true"
        />
      </button>
    </div>
  );
}
