import Link from "next/link";

import { ExplorationWorkflow } from "@/components/exploration";
import {
  CompassIcon,
  FolderIcon,
  PlayActivityIcon,
} from "@/components/layout/Icons";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";

export default function OverviewPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[{ label: "Overview" }]}
        title="Welcome to TestPilot AI"
        description="Explore public websites in read-only mode, verify DOM evidence, generate grounded test plans with Gemini, and run deterministic Playwright checks."
        badge={<Badge variant="accent">Workspace Ready</Badge>}
      />

      <ExplorationWorkflow />

      <Card className="border-indigo-200/80 bg-white">
        <CardContent className="flex flex-col gap-4 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                Verification Pipeline
              </h2>
              <Badge variant="success">Active</Badge>
            </div>
            <p className="max-w-2xl text-sm text-slate-600">
              Use Explore &amp; Generate for combined DOM-grounded test plans,
              Explore Only to inspect saved evidence before generating tests, or
              URL-Only Quick Plan for fast proposed scenarios. Select eligible
              deterministic cases after grounded generation to run read-only
              Playwright checks.
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Link
              href="/test-plans"
              className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              Browse Test Plans
            </Link>
            <Link
              href="/executions"
              className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              View Executions
            </Link>
          </div>
        </CardContent>
      </Card>

      <section
        aria-label="Workspace summaries"
        className="grid gap-5 md:grid-cols-3"
      >
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Projects</CardTitle>
              <CardDescription>Tracked website origins</CardDescription>
            </div>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
              <FolderIcon className="h-4 w-4" aria-hidden="true" />
            </span>
          </CardHeader>
          <CardContent>
            <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center">
              <p className="text-sm font-medium text-slate-700">
                Origin workspaces
              </p>
              <p className="mt-1 text-xs leading-5 text-slate-500">
                Website origins are grouped automatically when explorations or
                test plans are saved to PostgreSQL.
              </p>
              <div className="mt-4">
                <Link
                  href="/projects"
                  className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  Browse Projects
                </Link>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Explorations</CardTitle>
              <CardDescription>
                TinyFish &amp; DOM inspection snapshots
              </CardDescription>
            </div>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
              <CompassIcon className="h-4 w-4" aria-hidden="true" />
            </span>
          </CardHeader>
          <CardContent>
            <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center">
              <p className="text-sm font-medium text-slate-700">
                Saved evidence snapshots
              </p>
              <p className="mt-1 text-xs leading-5 text-slate-500">
                Review inspected pages, verified DOM selectors, and resume
                grounded test generation without re-crawling.
              </p>
              <div className="mt-4">
                <Link
                  href="/explorations"
                  className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  Browse Saved Explorations
                </Link>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Executions</CardTitle>
              <CardDescription>
                Deterministic Playwright test runs
              </CardDescription>
            </div>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
              <PlayActivityIcon className="h-4 w-4" aria-hidden="true" />
            </span>
          </CardHeader>
          <CardContent>
            <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center">
              <p className="text-sm font-medium text-slate-700">
                Execution history &amp; evidence
              </p>
              <p className="mt-1 text-xs leading-5 text-slate-500">
                Inspect persisted Playwright runs, step-level assertions,
                screenshots, and blocked-test repairs.
              </p>
              <div className="mt-4">
                <Link
                  href="/executions"
                  className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 shadow-xs transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  Browse Executions
                </Link>
              </div>
            </div>
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
