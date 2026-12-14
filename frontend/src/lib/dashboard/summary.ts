import { isApiError, type ApiErrorCategory } from "@/lib/api/errors";
import type {
  DashboardExecutionRunCounts,
  DashboardSummaryResponse,
  DashboardTestCaseOutcomeCounts,
} from "@/lib/types/testpilot";

export interface DashboardErrorMessage {
  title: string;
  message: string;
  status: number | null;
  category: ApiErrorCategory | null;
}

export interface DashboardMetric {
  label: string;
  value: string;
  href: string;
}

export interface DashboardStatusBreakdownItem {
  key: string;
  label: string;
  count: number;
  percentage: number;
}

const DASHBOARD_METRIC_DEFINITIONS = [
  { field: "total_projects", label: "Total Projects", href: "/projects" },
  { field: "total_explorations", label: "Total Explorations", href: "/explorations" },
  { field: "total_test_plans", label: "Total Test Plans", href: "/test-plans" },
  { field: "total_test_cases", label: "Total Test Cases", href: "/test-plans" },
  { field: "total_executions", label: "Total Executions", href: "/executions" },
] as const satisfies readonly {
  field: keyof Pick<
    DashboardSummaryResponse,
    | "total_projects"
    | "total_explorations"
    | "total_test_plans"
    | "total_test_cases"
    | "total_executions"
  >;
  label: string;
  href: string;
}[];

const EXECUTION_RUN_STATUS_LABELS = [
  ["passed", "Passed"],
  ["failed", "Failed"],
  ["blocked", "Blocked"],
  ["partial", "Partial"],
  ["error", "Error"],
  ["other", "Other"],
] as const satisfies readonly (readonly [keyof DashboardExecutionRunCounts, string])[];

const TEST_CASE_OUTCOME_STATUS_LABELS = [
  ["passed", "Passed"],
  ["failed", "Failed"],
  ["blocked", "Blocked"],
  ["skipped", "Skipped"],
  ["error", "Error"],
  ["other", "Other"],
] as const satisfies readonly (readonly [keyof DashboardTestCaseOutcomeCounts, string])[];

export function formatDashboardCount(value: number, locale?: string): string {
  if (!Number.isFinite(value) || value < 0) {
    return "—";
  }

  return new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(value);
}

export function getDashboardMetrics(
  summary: DashboardSummaryResponse,
): DashboardMetric[] {
  return DASHBOARD_METRIC_DEFINITIONS.map(({ field, label, href }) => ({
    label,
    value: formatDashboardCount(summary[field]),
    href,
  }));
}

export function getExecutionRunTotal(counts: DashboardExecutionRunCounts): number {
  return (
    counts.passed +
    counts.failed +
    counts.blocked +
    counts.partial +
    counts.error +
    counts.other
  );
}

export function getTestCaseOutcomeTotal(
  counts: DashboardTestCaseOutcomeCounts,
): number {
  return (
    counts.passed +
    counts.failed +
    counts.blocked +
    counts.skipped +
    counts.error +
    counts.other
  );
}

export function getExecutionRunPercentage(
  counts: DashboardExecutionRunCounts,
  status: string,
): number {
  const total = getExecutionRunTotal(counts);
  if (total === 0) {
    return 0;
  }

  return (getDashboardStatusCount(counts, status) / total) * 100;
}

export function getTestCaseOutcomePercentage(
  counts: DashboardTestCaseOutcomeCounts,
  status: string,
): number {
  const total = getTestCaseOutcomeTotal(counts);
  if (total === 0) {
    return 0;
  }

  return (getDashboardStatusCount(counts, status) / total) * 100;
}

export function getDashboardStatusCount(
  counts: DashboardExecutionRunCounts | DashboardTestCaseOutcomeCounts,
  status: string,
): number {
  const count = Object.entries(counts).find(([key]) => key === status)?.[1];
  return typeof count === "number" ? count : counts.other;
}

export function getExecutionRunBreakdown(
  counts: DashboardExecutionRunCounts,
): DashboardStatusBreakdownItem[] {
  return EXECUTION_RUN_STATUS_LABELS.map(([key, label]) => ({
    key,
    label,
    count: counts[key],
    percentage: getExecutionRunPercentage(counts, key),
  }));
}

export function getTestCaseOutcomeBreakdown(
  counts: DashboardTestCaseOutcomeCounts,
): DashboardStatusBreakdownItem[] {
  return TEST_CASE_OUTCOME_STATUS_LABELS.map(([key, label]) => ({
    key,
    label,
    count: counts[key],
    percentage: getTestCaseOutcomePercentage(counts, key),
  }));
}

export function hasDashboardActivity(summary: DashboardSummaryResponse): boolean {
  return (
    summary.total_projects > 0 ||
    summary.total_explorations > 0 ||
    summary.total_test_plans > 0 ||
    summary.total_test_cases > 0 ||
    summary.total_executions > 0 ||
    summary.recent_explorations.length > 0 ||
    summary.recent_executions.length > 0
  );
}

export function formatDashboardError(error: unknown): DashboardErrorMessage {
  if (!isApiError(error)) {
    return {
      title: "Dashboard unavailable",
      message: "An unexpected error occurred while loading dashboard data.",
      status: null,
      category: null,
    };
  }

  if (error.status === 503) {
    return {
      title: "Dashboard data unavailable",
      message:
        "The database is not configured or is temporarily unavailable. Try again later.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status === 429) {
    return {
      title: "Too many requests",
      message: "The dashboard service is rate-limiting requests. Wait and try again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.category === "timeout_error") {
    return {
      title: "Dashboard request timed out",
      message: "The dashboard took too long to respond. Try again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.category === "network_error") {
    return {
      title: "Backend unavailable",
      message: "Could not reach the backend. Check your connection and try again.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.category === "aborted") {
    return {
      title: "Dashboard request cancelled",
      message: "The dashboard request was cancelled.",
      status: error.status,
      category: error.category,
    };
  }
  if (error.status !== null && error.status >= 500) {
    return {
      title: "Dashboard unavailable",
      message: "The backend could not load dashboard data. Try again later.",
      status: error.status,
      category: error.category,
    };
  }

  return {
    title: "Dashboard unavailable",
    message: "The dashboard request could not be completed. Try again.",
    status: error.status,
    category: error.category,
  };
}
