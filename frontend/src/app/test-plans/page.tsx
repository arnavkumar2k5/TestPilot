"use client";

import { Suspense } from "react";

import {
  SavedTestPlanList,
  SavedTestPlanListLoading,
} from "@/components/test-plans/SavedTestPlanList";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";

export default function TestPlansPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Test Plans" },
        ]}
        title="Saved Test Plans"
        description="Browse generated test plans saved by TestPilot."
        badge={<Badge variant="accent">Persisted Plans</Badge>}
      />
      <Suspense fallback={<SavedTestPlanListLoading />}>
        <SavedTestPlanList />
      </Suspense>
    </div>
  );
}
