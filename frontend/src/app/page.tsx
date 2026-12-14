import Link from "next/link";

import { OverviewClient } from "@/components/dashboard/OverviewClient";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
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

      <OverviewClient />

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

    </div>
  );
}
