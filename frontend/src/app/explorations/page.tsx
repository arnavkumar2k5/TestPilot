"use client";

import { Suspense } from "react";

import {
  SavedExplorationList,
  SavedExplorationListLoading,
} from "@/components/explorations/SavedExplorationList";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/Badge";

export default function ExplorationsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Explorations" },
        ]}
        title="Saved Explorations"
        description="Browse persisted website explorations and DOM inspection snapshots."
        badge={<Badge variant="accent">Persisted Snapshots</Badge>}
      />
      <Suspense fallback={<SavedExplorationListLoading />}>
        <SavedExplorationList />
      </Suspense>
    </div>
  );
}
