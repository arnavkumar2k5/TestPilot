import Link from "next/link";

import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import type { ExecutionHistoryItem } from "@/lib/types/testpilot";

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function getStatusVariant(status: string): BadgeVariant {
  switch (status.toLowerCase()) {
    case "passed":
      return "success";
    case "failed":
    case "error":
      return "danger";
    case "blocked":
    case "partial":
      return "warning";
    default:
      return "neutral";
  }
}

function formatDuration(durationMs: number): string {
  if (!Number.isFinite(durationMs) || durationMs <= 0) {
    return "0ms";
  }
  if (durationMs < 1000) {
    return `${Math.round(durationMs)}ms`;
  }

  const totalSeconds = durationMs / 1000;
  if (totalSeconds < 60) {
    return `${totalSeconds >= 10 ? totalSeconds.toFixed(1) : totalSeconds.toFixed(2)}s`;
  }

  const roundedTotalSeconds = Math.round(totalSeconds);
  const minutes = Math.floor(roundedTotalSeconds / 60);
  const seconds = roundedTotalSeconds % 60;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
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

export interface ExecutionHistoryRowProps {
  execution: ExecutionHistoryItem;
}

export function ExecutionHistoryRow({ execution }: ExecutionHistoryRowProps) {
  const detailHref = `/executions/${encodeURIComponent(execution.execution_id)}`;

  return (
    <Card className="transition-colors hover:border-slate-300">
      <CardHeader>
        <div className="min-w-0">
          <CardTitle>
            <Link
              href={detailHref}
              className="break-all font-mono text-sm font-semibold text-slate-900 hover:text-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              {execution.execution_id}
            </Link>
          </CardTitle>
          <CardDescription>
            <span className="break-all font-mono">{execution.url}</span>
          </CardDescription>
        </div>
        <Badge variant={getStatusVariant(execution.status)}>
          {formatLabel(execution.status)}
        </Badge>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="font-medium uppercase tracking-wide text-slate-500">
              Created
            </dt>
            <dd className="mt-1 text-slate-800">
              {formatDate(execution.created_at)}
            </dd>
          </div>
          <div>
            <dt className="font-medium uppercase tracking-wide text-slate-500">
              Duration
            </dt>
            <dd className="mt-1 tabular-nums text-slate-800">
              {formatDuration(execution.total_duration_ms)}
            </dd>
          </div>
          <div>
            <dt className="font-medium uppercase tracking-wide text-slate-500">
              Tests
            </dt>
            <dd className="mt-1 text-slate-800">
              {execution.completed_count} completed / {execution.total_requested} requested
            </dd>
          </div>
          <div>
            <dt className="font-medium uppercase tracking-wide text-slate-500">
              Attempted / Executed
            </dt>
            <dd className="mt-1 text-slate-800">
              {execution.attempted_count} / {execution.executed_count}
            </dd>
          </div>
        </dl>
        <div className="mt-3 flex flex-wrap gap-2">
          <Badge variant="success">Passed: {execution.passed_count}</Badge>
          <Badge variant="danger">Failed: {execution.failed_count}</Badge>
          <Badge variant="warning">Blocked: {execution.blocked_count}</Badge>
          <Badge variant="neutral">
            Automation errors: {execution.automation_error_count}
          </Badge>
        </div>
        <div className="mt-3">
          <Link
            href={detailHref}
            className="text-xs font-semibold text-indigo-700 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            View execution details
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
