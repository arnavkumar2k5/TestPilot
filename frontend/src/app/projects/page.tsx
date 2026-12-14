"use client";

import { Suspense } from "react";

import { PageHeader } from "@/components/layout/PageHeader";
import {
  ProjectList,
  ProjectListLoading,
} from "@/components/projects/ProjectList";
import { Badge } from "@/components/ui/Badge";

export default function ProjectsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        breadcrumbs={[
          { label: "Overview", href: "/" },
          { label: "Projects" },
        ]}
        title="Projects"
        description="Browse tracked website origins and view associated explorations, test plans, and execution runs."
        badge={<Badge variant="accent">Tracked Origins</Badge>}
      />
      <Suspense fallback={<ProjectListLoading />}>
        <ProjectList />
      </Suspense>
    </div>
  );
}
