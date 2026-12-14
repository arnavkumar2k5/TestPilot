import Link from "next/link";

import {
  formatEntityCount,
  formatProjectDate,
  formatProjectName,
  formatProjectOrigin,
} from "@/components/projects/projectsList";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import type { ProjectSummary } from "@/lib/types/testpilot";

export interface ProjectCardProps {
  project: ProjectSummary;
}

export function ProjectCard({ project }: ProjectCardProps) {
  const displayName = formatProjectName(project.name, project.hostname);
  const origin = formatProjectOrigin(project);

  return (
    <Link
      href={`/projects/${encodeURIComponent(project.id)}`}
      aria-label={`View project ${displayName}`}
      className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
    >
      <Card className="transition-colors hover:border-slate-300">
        <CardHeader className="flex-col gap-3 sm:flex-row sm:items-start">
          <div className="min-w-0 flex-1">
            <CardTitle className="break-words text-base">{displayName}</CardTitle>
            <CardDescription className="mt-1 break-all font-mono text-slate-600">
              {origin}
            </CardDescription>
          </div>

          <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
            <Badge variant="accent">
              {formatEntityCount(project.explorations_count, "exploration")}
            </Badge>
            <Badge variant="neutral">
              {formatEntityCount(project.test_plans_count, "test plan")}
            </Badge>
            <Badge variant="neutral">
              {formatEntityCount(project.executions_count, "execution")}
            </Badge>
          </div>
        </CardHeader>

        <CardContent>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Hostname
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {project.hostname.trim() || "Not available"}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Project ID
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {project.id}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Created
              </dt>
              <dd className="mt-1 text-sm text-slate-900">
                {formatProjectDate(project.created_at)}
              </dd>
            </div>

            <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Updated
              </dt>
              <dd className="mt-1 text-sm text-slate-900">
                {formatProjectDate(project.updated_at)}
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>
    </Link>
  );
}
