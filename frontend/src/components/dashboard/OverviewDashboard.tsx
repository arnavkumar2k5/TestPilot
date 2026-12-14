"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { formatExplorationDate } from "@/components/explorations/explorationsList";
import { RefreshIcon } from "@/components/layout/Icons";
import {
  Badge,
  type BadgeVariant,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import { getDashboardSummary } from "@/lib/api";
import { createDashboardSummaryRequestController } from "@/lib/dashboard/requestController";
import {
  formatDashboardCount,
  formatDashboardError,
  getDashboardMetrics,
  getExecutionRunBreakdown,
  getExecutionRunTotal,
  getTestCaseOutcomeBreakdown,
  getTestCaseOutcomeTotal,
  hasDashboardActivity,
} from "@/lib/dashboard/summary";
import type {
  DashboardStatusBreakdownItem,
  DashboardErrorMessage,
} from "@/lib/dashboard/summary";
import type { DashboardSummaryRequestController } from "@/lib/dashboard/requestController";
import type {
  DashboardSummaryResponse,
  ExecutionHistoryItem,
  ExplorationSummaryItem,
} from "@/lib/types/testpilot";

interface DashboardState {
  summary: DashboardSummaryResponse | null;
  error: DashboardErrorMessage | null;
  loading: boolean;
}

function getStatusVariant(status: string): BadgeVariant {
  switch (status.toLowerCase()) {
    case "completed":
    case "passed":
      return "success";
    case "partial":
    case "blocked":
    case "skipped":
      return "warning";
    case "failed":
    case "error":
      return "danger";
    default:
      return "neutral";
  }
}

function formatStatus(status: string): string {
  const normalized = status.trim();
  return normalized
    ? normalized
        .replaceAll("_", " ")
        .replace(/\b\w/g, (character) => character.toUpperCase())
    : "Unknown";
}

function DashboardLoading() {
  return (
    <div
      role="status"
      aria-label="Loading dashboard summary"
      aria-busy="true"
      className="space-y-5"
    >
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {Array.from({ length: 5 }, (_, index) => (
          <Card key={index} aria-hidden="true">
            <CardContent className="animate-pulse space-y-3 py-5">
              <div className="h-3 w-2/3 rounded bg-slate-200" />
              <div className="h-7 w-1/3 rounded bg-slate-200" />
            </CardContent>
          </Card>
        ))}
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        {Array.from({ length: 2 }, (_, index) => (
          <Card key={index} aria-hidden="true">
            <CardContent className="animate-pulse space-y-4 py-5">
              <div className="h-4 w-1/3 rounded bg-slate-200" />
              {Array.from({ length: 4 }, (_, row) => (
                <div key={row} className="h-10 rounded bg-slate-100" />
              ))}
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

function MetricCards({ summary }: { summary: DashboardSummaryResponse }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
      {getDashboardMetrics(summary).map((metric) => (
        <Link
          key={metric.label}
          href={metric.href}
          className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          <Card className="h-full transition-colors hover:border-indigo-300">
            <CardContent className="py-5">
              <p className="text-xs font-medium text-slate-500">{metric.label}</p>
              <p className="mt-2 text-2xl font-semibold tabular-nums tracking-tight text-slate-900">
                {metric.value}
              </p>
            </CardContent>
          </Card>
        </Link>
      ))}
    </div>
  );
}

const STATUS_BAR_CLASSES: Record<string, string> = {
  passed: "bg-emerald-500",
  failed: "bg-rose-500",
  blocked: "bg-amber-500",
  partial: "bg-orange-500",
  skipped: "bg-slate-400",
  error: "bg-rose-700",
  other: "bg-slate-400",
};

function StatusBreakdown({
  title,
  description,
  items,
  total,
}: {
  title: string;
  description: string;
  items: DashboardStatusBreakdownItem[];
  total: number;
}) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        <Badge variant="neutral">{formatDashboardCount(total)} total</Badge>
      </CardHeader>
      <CardContent>
        <ul className="grid gap-3 sm:grid-cols-2">
          {items.map((item) => (
            <li
              key={item.key}
              aria-label={`${item.label}: ${formatDashboardCount(item.count)}, ${item.percentage.toFixed(1)} percent`}
              className="rounded-lg border border-slate-200 bg-slate-50/60 px-3.5 py-3"
            >
              <div className="flex items-center justify-between gap-3">
                <Badge variant={getStatusVariant(item.key)} dot>
                  {item.label}
                </Badge>
                <span className="text-sm font-semibold tabular-nums text-slate-900">
                  {formatDashboardCount(item.count)}
                </span>
              </div>
              <div
                className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-200"
                aria-hidden="true"
              >
                <div
                  className={`h-full rounded-full transition-[width] ${STATUS_BAR_CLASSES[item.key] ?? STATUS_BAR_CLASSES.other}`}
                  style={{ width: `${item.percentage}%` }}
                />
              </div>
              <p className="mt-1.5 text-right text-[11px] tabular-nums text-slate-500">
                {item.percentage.toFixed(1)}%
              </p>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function ActivityEmptyState({ kind }: { kind: "explorations" | "executions" }) {
  return (
    <p className="rounded-lg border border-dashed border-slate-200 bg-slate-50 px-4 py-5 text-center text-sm text-slate-500">
      No recent {kind} to display.
    </p>
  );
}

function RecentExplorations({
  explorations,
}: {
  explorations: ExplorationSummaryItem[];
}) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Recent Explorations</CardTitle>
          <CardDescription>Latest saved website inspections</CardDescription>
        </div>
        <Link
          href="/explorations"
          className="text-xs font-semibold text-indigo-700 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          View all
        </Link>
      </CardHeader>
      <CardContent>
        {explorations.length === 0 ? (
          <ActivityEmptyState kind="explorations" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {explorations.slice(0, 5).map((exploration) => {
              const href = `/explorations/${encodeURIComponent(exploration.exploration_id)}`;
              return (
                <li key={exploration.id} className="py-3 first:pt-0 last:pb-0">
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <Link
                      href={href}
                      aria-label={`View exploration for ${exploration.url}`}
                      className="min-w-0 flex-1 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                    >
                      <p className="break-all text-sm font-medium text-slate-900 hover:text-indigo-700">
                        {exploration.url}
                      </p>
                      <p className="mt-1 text-xs text-slate-500">
                        {exploration.scope.trim() || "Default exploration scope"}
                      </p>
                      <p className="mt-1 text-xs text-slate-500">
                        {formatExplorationDate(exploration.created_at)}
                        <span className="mx-1.5" aria-hidden="true">
                          ·
                        </span>
                        {formatDashboardCount(exploration.pages_count)} pages
                        <span className="mx-1.5" aria-hidden="true">
                          ·
                        </span>
                        <span className="break-all">
                          Project {exploration.project_id}
                        </span>
                      </p>
                    </Link>
                    <Badge variant={getStatusVariant(exploration.status)} dot>
                      {formatStatus(exploration.status)}
                    </Badge>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function RecentExecutions({ executions }: { executions: ExecutionHistoryItem[] }) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Recent Executions</CardTitle>
          <CardDescription>Latest persisted Playwright runs</CardDescription>
        </div>
        <Link
          href="/executions"
          className="text-xs font-semibold text-indigo-700 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          View all
        </Link>
      </CardHeader>
      <CardContent>
        {executions.length === 0 ? (
          <ActivityEmptyState kind="executions" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {executions.slice(0, 5).map((execution) => (
              <li key={execution.id} className="py-3 first:pt-0 last:pb-0">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                  <Link
                    href={`/executions/${encodeURIComponent(execution.execution_id)}`}
                    aria-label={`View execution ${execution.execution_id}`}
                    className="min-w-0 flex-1 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                  >
                    <p className="break-all font-mono text-sm font-medium text-slate-900 hover:text-indigo-700">
                      {execution.execution_id}
                    </p>
                    <p className="mt-1 break-all text-xs text-slate-600">
                      {execution.url}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      {formatExplorationDate(execution.created_at)}
                      <span className="mx-1.5" aria-hidden="true">
                        ·
                      </span>
                      {formatDashboardCount(execution.completed_count)} completed of{" "}
                      {formatDashboardCount(execution.total_requested)} tests
                      <span className="mx-1.5" aria-hidden="true">
                        ·
                      </span>
                      <span className="break-all">
                        Project {execution.project_id}
                      </span>
                    </p>
                  </Link>
                  <Badge variant={getStatusVariant(execution.status)} dot>
                    {formatStatus(execution.status)}
                  </Badge>
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function OverviewDashboard({
  onRefreshReady,
}: {
  onRefreshReady?: (refresh: () => void) => void;
}) {
  const [state, setState] = useState<DashboardState>({
    summary: null,
    error: null,
    loading: true,
  });
  const requestControllerRef =
    useRef<DashboardSummaryRequestController | null>(null);
  const refresh = useCallback(() => {
    const requestController = requestControllerRef.current;
    if (!requestController) {
      return;
    }

    void requestController.load({
      onStart: () => {
        setState((previous) => ({
          ...previous,
          loading: true,
          error: null,
        }));
      },
      onSuccess: (summary) => {
        setState({ summary, error: null, loading: false });
      },
      onError: (error) => {
        setState((previous) => ({
          ...previous,
          error: formatDashboardError(error),
          loading: false,
        }));
      },
    });
  }, []);

  useEffect(() => {
    const requestController = createDashboardSummaryRequestController(
      (options) => getDashboardSummary(options),
    );
    requestControllerRef.current = requestController;
    refresh();
    return () => {
      requestController.dispose();
      if (requestControllerRef.current === requestController) {
        requestControllerRef.current = null;
      }
    };
  }, [refresh]);

  useEffect(() => {
    onRefreshReady?.(() => {
      void refresh();
    });
  }, [onRefreshReady, refresh]);

  const { summary, error, loading } = state;
  const executionBreakdown = summary
    ? getExecutionRunBreakdown(summary.execution_runs_by_status)
    : [];
  const outcomeBreakdown = summary
    ? getTestCaseOutcomeBreakdown(summary.test_case_outcomes)
    : [];

  return (
    <section aria-labelledby="dashboard-heading" className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2
            id="dashboard-heading"
            className="text-lg font-semibold tracking-tight text-slate-900"
          >
            Workspace Dashboard
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            A current summary of saved projects, explorations, test plans, and runs.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={loading}
          aria-busy={loading}
          onClick={() => void refresh()}
          leftIcon={
            <RefreshIcon
              className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
          }
        >
          {loading && summary ? "Refreshing..." : "Refresh"}
        </Button>
      </div>

      {loading && summary ? (
        <p className="sr-only" role="status" aria-live="polite">
          Refreshing dashboard data.
        </p>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-4 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold text-rose-950">{error.title}</p>
              {error.status !== null ? (
                <Badge variant="danger">HTTP {error.status}</Badge>
              ) : null}
            </div>
            <p className="text-sm text-rose-800">{error.message}</p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void refresh()}
          >
            Retry
          </Button>
        </div>
      ) : null}

      {loading && !summary ? (
        <DashboardLoading />
      ) : summary ? (
        <>
          <MetricCards summary={summary} />
          <div className="grid gap-5 lg:grid-cols-2">
            <StatusBreakdown
              title="Execution Status"
              description="Persisted execution runs grouped by status"
              items={executionBreakdown}
              total={getExecutionRunTotal(summary.execution_runs_by_status)}
            />
            <StatusBreakdown
              title="Test Case Outcomes"
              description="Test-case results recorded across execution runs"
              items={outcomeBreakdown}
              total={getTestCaseOutcomeTotal(summary.test_case_outcomes)}
            />
          </div>

          {!hasDashboardActivity(summary) ? (
            <div
              role="status"
              className="rounded-xl border border-dashed border-indigo-200 bg-indigo-50/60 px-5 py-4 text-sm text-indigo-950"
            >
              <p className="font-semibold">No dashboard activity yet</p>
              <p className="mt-1 text-indigo-900">
                Start with the Explore &amp; Generate workflow above to create
                saved explorations and test plans.
              </p>
            </div>
          ) : null}

          <div className="grid gap-5 lg:grid-cols-2">
            <RecentExplorations
              explorations={summary.recent_explorations.slice(0, 5)}
            />
            <RecentExecutions
              executions={summary.recent_executions.slice(0, 5)}
            />
          </div>
        </>
      ) : null}
    </section>
  );
}
