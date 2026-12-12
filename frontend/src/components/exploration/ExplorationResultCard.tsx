import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import type { ExplorationStatus, WebsiteExploration } from "@/lib/types/testpilot";

export interface ExplorationResultCardProps {
  exploration: WebsiteExploration;
}

const STATUS_BADGE_MAP: Record<
  ExplorationStatus,
  { variant: BadgeVariant; label: string }
> = {
  completed: { variant: "success", label: "Completed" },
  partial: { variant: "warning", label: "Partial" },
  failed: { variant: "danger", label: "Failed" },
};

export function ExplorationResultCard({ exploration }: ExplorationResultCardProps) {
  const statusMeta = STATUS_BADGE_MAP[exploration.status];
  const displayTitle = exploration.title ?? exploration.url;

  return (
    <Card aria-labelledby="exploration-result-heading">
      <CardHeader>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle id="exploration-result-heading" className="truncate text-base">
              {displayTitle}
            </CardTitle>
            <Badge variant={statusMeta.variant} dot>
              {statusMeta.label}
            </Badge>
          </div>
          <CardDescription className="mt-1 break-all font-mono text-xs text-slate-600">
            {exploration.url}
          </CardDescription>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {exploration.status === "partial" ? (
          <div
            role="status"
            className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900"
          >
            <p className="font-semibold">Partial exploration result</p>
            <p className="mt-0.5 text-amber-800">
              {exploration.authentication_required
                ? "Read-only exploration encountered an authentication gate and stopped before covering restricted areas."
                : "Some routes or DOM checks could not be completed during read-only exploration."}
            </p>
          </div>
        ) : null}

        <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {exploration.exploration_id ? (
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Exploration ID
              </dt>
              <dd className="mt-1 truncate font-mono text-xs font-semibold text-slate-900">
                {exploration.exploration_id}
              </dd>
            </div>
          ) : null}

          <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Inspected Pages
            </dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
              {exploration.pages.length}
            </dd>
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
            <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              Discovered Routes
            </dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
              {exploration.discovered_routes.length}
            </dd>
          </div>
        </dl>

        {exploration.exploration_summary ? (
          <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Exploration Summary
            </h3>
            <p className="mt-1.5 text-sm leading-6 text-slate-700">
              {exploration.exploration_summary}
            </p>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
