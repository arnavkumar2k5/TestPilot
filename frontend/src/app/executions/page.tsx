"use client";

import { Suspense } from "react";

import {
  ExecutionHistoryList,
  ExecutionHistoryListLoading,
} from "@/components/execution-history/ExecutionHistoryList";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";

export default function ExecutionsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Executions" },
        ]}
        title="Execution History"
        description="Review persisted deterministic Playwright execution runs."
        badge={<Badge variant="accent">Persisted Results</Badge>}
      />
      <Suspense fallback={<ExecutionHistoryListLoading />}>
        <ExecutionHistoryList />
      </Suspense>
    </div>
  );
}
