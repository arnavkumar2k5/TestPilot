import Link from "next/link";

import {
  formatExplorationDate,
  formatExplorationDuration,
  getExplorationStatusBadge,
} from "@/components/explorations/explorationsList";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import type { ExplorationSummaryItem } from "@/lib/types/testpilot";

export interface SavedExplorationCardProps {
  exploration: ExplorationSummaryItem;
}

export function SavedExplorationCard({ exploration }: SavedExplorationCardProps) {
  const statusMeta = getExplorationStatusBadge(exploration.status);
  const scopeText = exploration.scope.trim() || "Default exploration scope";

  return (
    <Link
      href={`/explorations/${encodeURIComponent(exploration.exploration_id)}`}
      aria-label={`View saved exploration for ${exploration.url}`}
      className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
    >
      <Card className="transition-colors hover:border-slate-300">
        <CardHeader>
          <div className="min-w-0 flex-1">
            <CardTitle className="break-all font-mono">{exploration.url}</CardTitle>
            <CardDescription className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="break-all font-mono text-slate-600">
                {exploration.exploration_id}
              </span>
              <span>Created {formatExplorationDate(exploration.created_at)}</span>
            </CardDescription>
          </div>

          <div className="flex shrink-0 flex-wrap justify-end gap-2">
            <Badge variant={statusMeta.variant} dot>
              {statusMeta.label}
            </Badge>
            {exploration.inspection_performed ? (
              <Badge variant="info">DOM Inspected</Badge>
            ) : null}
            {exploration.authentication_required ? (
              <Badge variant="warning">Auth Required</Badge>
            ) : null}
          </div>
        </CardHeader>

        <CardContent>
          <p className="break-words text-sm leading-6 text-slate-700">
            {scopeText}
          </p>

          <dl className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Pages
              </dt>
              <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">
                {exploration.pages_count}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Links
              </dt>
              <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">
                {exploration.links_count}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Forms
              </dt>
              <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">
                {exploration.forms_count}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Duration
              </dt>
              <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">
                {formatExplorationDuration(exploration.duration_seconds)}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 sm:col-span-2 lg:col-span-1">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Project ID
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {exploration.project_id}
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>
    </Link>
  );
}
