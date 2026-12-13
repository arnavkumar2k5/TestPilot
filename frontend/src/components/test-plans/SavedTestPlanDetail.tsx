import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui";
import { SavedTestCaseCard } from "@/components/test-plans/SavedTestCaseCard";
import type { TestPlanDetail } from "@/lib/types/testpilot";

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function formatDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Date unavailable";
  }

  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function getStatusVariant(
  status: string | null,
): "neutral" | "accent" | "success" | "warning" | "danger" | "info" {
  switch (status?.toLowerCase()) {
    case "completed":
    case "passed":
      return "success";
    case "partial":
      return "warning";
    case "failed":
    case "error":
      return "danger";
    case "proposed":
      return "accent";
    case "running":
      return "info";
    default:
      return "neutral";
  }
}

function MetadataField({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className="mt-1 break-words text-sm text-slate-900">{value}</dd>
    </div>
  );
}

export function SavedTestPlanDetail({ detail }: { detail: TestPlanDetail }) {
  const plan = detail.test_plan;
  const explorationId = detail.exploration_id ?? plan.exploration_id;
  const explorationStatus = detail.exploration_status ?? plan.exploration_status;

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row">
          <div className="min-w-0">
            <CardTitle className="break-all font-mono text-base">
              {plan.url}
            </CardTitle>
            <CardDescription>Saved test plan</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant={getStatusVariant(detail.status)} dot>
              Plan: {formatLabel(detail.status)}
            </Badge>
            <Badge variant={plan.inspection_performed ? "success" : "neutral"}>
              Inspection: {plan.inspection_performed ? "Performed" : "Not performed"}
            </Badge>
            {explorationStatus ? (
              <Badge variant={getStatusVariant(explorationStatus)}>
                Exploration: {formatLabel(explorationStatus)}
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <MetadataField label="URL" value={detail.url} />
            <MetadataField label="Scope" value={plan.scope} />
            <MetadataField label="Model" value={plan.model} />
            <MetadataField
              label="Test cases"
              value={String(plan.test_cases.length)}
            />
            <MetadataField label="Created" value={formatDate(detail.created_at)} />
            <MetadataField label="Updated" value={formatDate(detail.updated_at)} />
            <MetadataField
              label="Exploration ID"
              value={explorationId ?? "No exploration linked"}
            />
            {explorationStatus ? (
              <MetadataField
                label="Exploration status"
                value={formatLabel(explorationStatus)}
              />
            ) : null}
          </dl>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Plan summary</CardTitle>
            <CardDescription>Summary returned with the saved test plan.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
            {plan.summary}
          </p>
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-amber-950">
              Disclaimer
            </h3>
            <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-5 text-amber-900">
              {plan.disclaimer}
            </p>
          </div>
        </CardContent>
      </Card>

      <section aria-labelledby="saved-test-cases-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2
            id="saved-test-cases-heading"
            className="text-sm font-semibold text-slate-900"
          >
            Test cases
          </h2>
          <Badge variant="neutral">{plan.test_cases.length}</Badge>
        </div>
        {plan.test_cases.length > 0 ? (
          plan.test_cases.map((testCase) => (
            <SavedTestCaseCard key={testCase.test_id} testCase={testCase} />
          ))
        ) : (
          <Card>
            <CardContent>
              <p role="status" className="text-sm text-slate-600">
                No test cases were returned for this plan.
              </p>
            </CardContent>
          </Card>
        )}
      </section>
    </div>
  );
}
