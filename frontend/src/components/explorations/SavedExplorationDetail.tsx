"use client";

import Link from "next/link";

import { ExplorationEvidenceInspector } from "@/components/exploration/ExplorationEvidenceInspector";
import { ExplorationResultCard } from "@/components/exploration/ExplorationResultCard";
import {
  ExplorationTestGeneration,
  type ExplorationExistingPlanStatus,
} from "@/components/exploration/ExplorationTestGeneration";
import {
  formatOptionalInteger,
  formatOptionalMetadataText,
  type LinkedTestPlanState,
  type LinkedTestPlanStatus,
} from "@/components/explorations/explorationDetail";
import {
  formatExplorationDate,
  formatExplorationDuration,
  getExplorationStatusBadge,
} from "@/components/explorations/explorationsList";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui";
import type { ExplorationDetail } from "@/lib/types/testpilot";

export interface SavedExplorationDetailProps {
  detail: ExplorationDetail;
  linkedPlanState: LinkedTestPlanState;
  postGenerationRefreshFailed?: boolean;
  onRefreshLinkedPlan: () => void;
  onPlanGenerated: () => void;
}

function mapLinkedStatusToComponentProp(
  status: LinkedTestPlanStatus,
): ExplorationExistingPlanStatus {
  switch (status) {
    case "loading":
      return "loading";
    case "known_none":
      return "none";
    case "known_exists":
      return "exists";
    case "lookup_error":
    default:
      return "error";
  }
}

function MetadataField({
  label,
  value,
  monospace = false,
}: {
  label: string;
  value: string;
  monospace?: boolean;
}) {
  return (
    <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd
        className={`mt-1 text-slate-900 ${
          monospace ? "break-all font-mono text-xs" : "break-words text-sm"
        }`}
      >
        {value}
      </dd>
    </div>
  );
}

export function SavedExplorationDetail({
  detail,
  linkedPlanState,
  postGenerationRefreshFailed = false,
  onRefreshLinkedPlan,
  onPlanGenerated,
}: SavedExplorationDetailProps) {
  const statusMeta = getExplorationStatusBadge(detail.status);
  const componentPlanStatus = mapLinkedStatusToComponentProp(
    linkedPlanState.status,
  );
  const isLinkedLookupLoading = linkedPlanState.status === "loading";

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row">
          <div className="min-w-0">
            <CardTitle className="break-all font-mono text-base">
              {detail.url}
            </CardTitle>
            <CardDescription className="break-all font-mono">
              {detail.exploration_id}
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant={statusMeta.variant} dot>
              Status: {statusMeta.label}
            </Badge>
            <Badge variant={detail.inspection_performed ? "info" : "neutral"}>
              {detail.inspection_performed ? "DOM Inspected" : "Not Inspected"}
            </Badge>
            <Badge
              variant={detail.authentication_required ? "warning" : "neutral"}
            >
              {detail.authentication_required
                ? "Auth Required"
                : "Public Access"}
            </Badge>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Saved Scope
            </h2>
            <p className="mt-1.5 break-words text-sm leading-6 text-slate-700">
              {formatOptionalMetadataText(detail.scope)}
            </p>
          </div>

          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <MetadataField
              label="Exploration ID"
              value={detail.exploration_id}
              monospace
            />
            <MetadataField
              label="Project ID"
              value={detail.project_id}
              monospace
            />
            <MetadataField
              label="Created"
              value={formatExplorationDate(detail.created_at)}
            />
            <MetadataField
              label="Updated"
              value={formatExplorationDate(detail.updated_at)}
            />
            <MetadataField
              label="Run ID"
              value={formatOptionalMetadataText(detail.run_id)}
              monospace
            />
            <MetadataField
              label="Steps Taken"
              value={formatOptionalInteger(detail.steps_taken)}
            />
            <MetadataField
              label="Duration"
              value={formatExplorationDuration(detail.duration_seconds)}
            />
            <MetadataField
              label="Inspection & Auth"
              value={`${detail.inspection_performed ? "DOM inspected" : "Not inspected"} · ${detail.authentication_required ? "Auth required" : "No auth gate"}`}
            />
          </dl>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row sm:items-center">
          <div>
            <CardTitle>Linked Test Plan Status</CardTitle>
            <CardDescription>
              Saved test plan associated with exploration{" "}
              <span className="font-mono">{detail.exploration_id}</span>.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onRefreshLinkedPlan}
            disabled={isLinkedLookupLoading}
          >
            {isLinkedLookupLoading ? "Checking..." : "Refresh Plan Status"}
          </Button>
        </CardHeader>

        <CardContent className="space-y-3">
          {postGenerationRefreshFailed ? (
            <div
              role="alert"
              className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-950"
            >
              Test generation completed and saved your test plan, but refreshing
              the persisted plan UUID and timestamp failed. Use Refresh Plan
              Status to load the updated record.
            </div>
          ) : null}

          {linkedPlanState.status === "loading" ? (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-600"
            >
              <span
                className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600"
                aria-hidden="true"
              />
              Checking for an existing saved test plan...
            </div>
          ) : null}

          {linkedPlanState.status === "lookup_error" ? (
            <div
              role="alert"
              className="flex flex-col gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-950 sm:flex-row sm:items-center sm:justify-between"
            >
              <div>
                <p className="font-semibold">
                  Could not verify linked test plan
                </p>
                <p className="mt-0.5 text-amber-900">
                  {linkedPlanState.errorMessage ??
                    "Linked test plan lookup failed. Exploration evidence remains available below, and test generation is blocked until status is verified."}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onRefreshLinkedPlan}
              >
                Retry Lookup
              </Button>
            </div>
          ) : null}

          {linkedPlanState.status === "known_none" ? (
            <p
              role="status"
              className="rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-700"
            >
              No saved test plan exists for this exploration yet. You can
              generate an initial test plan below using the saved evidence.
            </p>
          ) : null}

          {linkedPlanState.status === "known_exists" && linkedPlanState.plan ? (
            <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Saved Plan UUID
                  </p>
                  <p className="mt-0.5 break-all font-mono text-xs text-slate-900">
                    {linkedPlanState.plan.id}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="accent">
                    {linkedPlanState.plan.test_cases_count}{" "}
                    {linkedPlanState.plan.test_cases_count === 1
                      ? "test case"
                      : "test cases"}
                  </Badge>
                  <Badge variant="neutral">{linkedPlanState.plan.status}</Badge>
                  <Link
                    href={`/test-plans/${encodeURIComponent(linkedPlanState.plan.id)}`}
                    className="inline-flex h-8 items-center justify-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-800 shadow-xs transition-colors hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                  >
                    Open Saved Test Plan
                  </Link>
                </div>
              </div>

              <dl className="grid gap-3 text-xs sm:grid-cols-3">
                <div>
                  <dt className="font-medium uppercase tracking-wide text-slate-500">
                    Model
                  </dt>
                  <dd className="mt-1 text-slate-800">
                    {linkedPlanState.plan.model}
                  </dd>
                </div>
                <div>
                  <dt className="font-medium uppercase tracking-wide text-slate-500">
                    Created
                  </dt>
                  <dd className="mt-1 text-slate-800">
                    {formatExplorationDate(linkedPlanState.plan.created_at)}
                  </dd>
                </div>
                <div>
                  <dt className="font-medium uppercase tracking-wide text-slate-500">
                    Updated
                  </dt>
                  <dd className="mt-1 text-slate-800">
                    {formatExplorationDate(linkedPlanState.plan.updated_at)}
                  </dd>
                </div>
              </dl>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <ExplorationResultCard exploration={detail.exploration} />

      <ExplorationEvidenceInspector exploration={detail.exploration} />

      <ExplorationTestGeneration
        exploration={detail.exploration}
        defaultScopeHint={detail.scope}
        existingPlanStatus={componentPlanStatus}
        existingPlan={linkedPlanState.plan}
        onExistingPlanRefresh={onRefreshLinkedPlan}
        onPlanGenerated={onPlanGenerated}
      />
    </div>
  );
}
