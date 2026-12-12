import type { ReactNode } from "react";

import { Badge, type BadgeVariant } from "@/components/ui/Badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/Card";
import type {
  ButtonInfo,
  DomInspectionStatus,
  EvidenceProvenance,
  FieldInfo,
  FormInfo,
  HeadingInfo,
  LinkInfo,
  PageInfo,
  WebsiteExploration,
} from "@/lib/types/testpilot";

export interface ExplorationEvidenceInspectorProps {
  exploration: WebsiteExploration;
}

const EXPLORATION_STATUS: Record<
  WebsiteExploration["status"],
  { label: string; variant: BadgeVariant }
> = {
  completed: { label: "Completed", variant: "success" },
  partial: { label: "Partial", variant: "warning" },
  failed: { label: "Failed", variant: "danger" },
};

const DOM_STATUS: Record<
  DomInspectionStatus,
  { label: string; variant: BadgeVariant }
> = {
  not_run: { label: "Not run", variant: "neutral" },
  completed: { label: "Completed", variant: "success" },
  partial: { label: "Partial", variant: "warning" },
  failed: { label: "Failed", variant: "danger" },
  blocked: { label: "Blocked", variant: "danger" },
  skipped: { label: "Skipped", variant: "neutral" },
};

const PROVENANCE: Record<
  EvidenceProvenance,
  { label: string; variant: BadgeVariant; description: string }
> = {
  explicit_dom: {
    label: "Explicit DOM",
    variant: "success",
    description: "Directly observed in the inspected DOM.",
  },
  provider_reported: {
    label: "Provider-reported",
    variant: "info",
    description: "Reported by the exploration provider; not independently DOM-verified.",
  },
  inferred: {
    label: "Inferred",
    variant: "warning",
    description: "Inferred from available evidence; not DOM-verified.",
  },
  unknown: {
    label: "Unknown",
    variant: "neutral",
    description: "The evidence source was not provided.",
  },
};

function EmptyState({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-3.5 py-3 text-xs leading-5 text-slate-500">
      {children}
    </p>
  );
}

function ProvenanceBadge({ value }: { value: EvidenceProvenance }) {
  const provenance = PROVENANCE[value];
  return (
    <Badge
      variant={provenance.variant}
      title={provenance.description}
      aria-label={`Evidence provenance: ${provenance.label}. ${provenance.description}`}
    >
      {provenance.label}
    </Badge>
  );
}

function MetadataValue({
  label,
  value,
  provenance,
}: {
  label: string;
  value: ReactNode;
  provenance?: EvidenceProvenance;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className="mt-0.5 break-words text-xs leading-5 text-slate-800">
        {value}
      </dd>
      {provenance ? (
        <dd className="mt-1">
          <ProvenanceBadge value={provenance} />
        </dd>
      ) : null}
    </div>
  );
}

function EvidenceSection({
  title,
  count,
  empty,
  emptyMessage,
  children,
}: {
  title: string;
  count: number | string;
  empty?: boolean;
  emptyMessage?: string;
  children: ReactNode;
}) {
  return (
    <details className="group rounded-lg border border-slate-200 bg-white">
      <summary className="flex cursor-pointer items-center justify-between gap-3 px-4 py-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
        <span className="text-sm font-semibold text-slate-900">{title}</span>
        <Badge variant="neutral">{count}</Badge>
      </summary>
      <div className="border-t border-slate-100 px-4 py-4">
        {empty ? <EmptyState>{emptyMessage ?? "No data was returned."}</EmptyState> : children}
      </div>
    </details>
  );
}

function BooleanValue({ value }: { value: boolean | null }) {
  if (value === null) {
    return "Not available";
  }
  return value ? "Yes" : "No";
}

function FieldEvidence({ field }: { field: FieldInfo }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
      <p className="mb-2 text-xs font-semibold text-slate-800">
        {field.name ?? field.placeholder ?? "Field metadata"}
      </p>
      <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <MetadataValue
          label="Field name"
          value={field.name ?? "Not provided"}
          provenance={field.name_evidence}
        />
        <MetadataValue
          label="Input type"
          value={field.type ?? "Not provided"}
          provenance={field.type_evidence}
        />
        <MetadataValue
          label="Element tag"
          value={field.tag ?? "Not provided"}
          provenance={field.tag_evidence}
        />
        <MetadataValue
          label="Placeholder"
          value={field.placeholder ?? "Not provided"}
          provenance={field.placeholder_evidence}
        />
        <MetadataValue
          label="Required"
          value={<BooleanValue value={field.required} />}
          provenance={field.required_evidence}
        />
        <MetadataValue
          label="Disabled"
          value={<BooleanValue value={field.disabled} />}
          provenance={field.disabled_evidence}
        />
        <MetadataValue
          label="Visible"
          value={<BooleanValue value={field.visible} />}
          provenance={field.visible_evidence}
        />
      </dl>
    </div>
  );
}

function LinkEvidence({ link }: { link: LinkInfo }) {
  return (
    <article className="rounded-lg border border-slate-200 bg-white p-3">
      <p className="break-words text-sm font-medium text-slate-900">
        {link.text ?? "Link text not provided"}
      </p>
      <p className="mt-1 break-all font-mono text-xs text-slate-600">
        {link.url ?? "Destination not provided"}
      </p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2">
        <MetadataValue
          label="Link type"
          value={link.link_type}
        />
        <MetadataValue
          label="Observed on page"
          value={link.page_url ?? "Not provided"}
        />
        <MetadataValue
          label="Link text evidence"
          value={PROVENANCE[link.text_evidence].label}
          provenance={link.text_evidence}
        />
        <MetadataValue
          label="Destination evidence"
          value={PROVENANCE[link.href_evidence].label}
          provenance={link.href_evidence}
        />
      </dl>
    </article>
  );
}

function ButtonEvidence({ button }: { button: ButtonInfo }) {
  return (
    <article className="rounded-lg border border-slate-200 bg-white p-3">
      <p className="break-words text-sm font-medium text-slate-900">
        {button.text ?? "Button label not provided"}
      </p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <MetadataValue label="Element tag" value={button.tag ?? "Not provided"} provenance={button.tag_evidence} />
        <MetadataValue label="Button type" value={button.button_type ?? "Not provided"} provenance={button.button_type_evidence} />
        <MetadataValue label="Element type" value={button.element_type ?? "Not provided"} />
        <MetadataValue label="Associated form" value={button.form_name ?? "Not provided"} />
        <MetadataValue label="Context" value={button.location_or_context ?? "Not provided"} />
        <MetadataValue label="Label evidence" value={PROVENANCE[button.text_evidence].label} provenance={button.text_evidence} />
      </dl>
    </article>
  );
}

function FormEvidence({ form }: { form: FormInfo }) {
  const fields = form.fields ?? [];
  return (
    <article className="rounded-lg border border-slate-200 bg-white p-3">
      <p className="text-sm font-medium text-slate-900">
        {form.form_name ?? "Form name not provided"}
      </p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2">
        <MetadataValue label="Form ID" value={form.form_id ?? "Not provided"} />
        <MetadataValue label="Page URL" value={form.page_url ?? "Not provided"} />
        <MetadataValue
          label="Submit button label"
          value={form.submit_button_label ?? "Not provided"}
          provenance={form.submit_evidence}
        />
        <MetadataValue
          label="Submit button tag"
          value={form.submit_button_tag ?? "Not provided"}
          provenance={form.submit_evidence}
        />
        <MetadataValue
          label="Submit button type"
          value={form.submit_button_type ?? "Not provided"}
          provenance={form.submit_evidence}
        />
        <MetadataValue
          label="Form submitted during exploration"
          value={form.submission_performed ? "Yes" : "No"}
        />
      </dl>
      <div className="mt-3">
        <h4 className="mb-2 text-xs font-semibold text-slate-700">
          Fields ({fields.length})
        </h4>
        {fields.length > 0 ? (
          <div className="space-y-2">
            {fields.map((field, index) => (
              <FieldEvidence key={`${field.name ?? field.type ?? "field"}-${index}`} field={field} />
            ))}
          </div>
        ) : (
          <EmptyState>No form fields were returned for this form.</EmptyState>
        )}
        <p className="mt-2 text-[11px] leading-5 text-slate-500">
          The response does not include a dedicated field-label property; field names and placeholders are shown when available.
        </p>
      </div>
    </article>
  );
}

function HeadingEvidence({ heading }: { heading: HeadingInfo }) {
  return (
    <article className="rounded-lg border border-slate-200 bg-white p-3">
      <p className="break-words text-sm font-medium text-slate-900">{heading.text}</p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <MetadataValue label="Heading tag" value={heading.tag ?? "Not provided"} provenance={heading.tag_evidence} />
        <MetadataValue label="Element tag" value={heading.element_tag ?? "Not provided"} />
        <MetadataValue label="ARIA heading" value={heading.is_aria_heading ? "Yes" : "No"} />
        <MetadataValue label="ARIA level" value={heading.aria_level?.toString() ?? "Not provided"} />
        <MetadataValue
          label="Accessible name"
          value={heading.accessible_name ?? "Not provided"}
          provenance={heading.accessible_name_evidence}
        />
        <MetadataValue label="Accessible-name source" value={heading.accessible_name_source} />
        <MetadataValue label="Page URL" value={heading.page_url ?? "Not provided"} />
      </dl>
    </article>
  );
}

function PageEvidence({ page, index }: { page: PageInfo; index: number }) {
  const status = DOM_STATUS[page.dom_inspection_status];
  const blockedResources = page.dom_blocked_resources ?? [];

  return (
    <details className="rounded-lg border border-slate-200 bg-slate-50/50">
      <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3.5 py-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-slate-900">
            {page.title ?? `Visited page ${index + 1}`}
          </span>
          <span className="mt-0.5 block break-all font-mono text-xs text-slate-600">
            {page.url}
          </span>
        </span>
        <Badge variant={status.variant}>{status.label}</Badge>
      </summary>
      <div className="border-t border-slate-200 px-3.5 py-3">
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <MetadataValue label="Page title" value={page.title ?? "Not provided"} />
          <MetadataValue label="DOM inspection status" value={status.label} />
          <MetadataValue
            label="Blocked requests"
            value={page.dom_blocked_requests_count.toString()}
          />
          <MetadataValue label="DOM server IP" value={page.dom_server_ip ?? "Not provided"} />
          <MetadataValue label="Description" value={page.description ?? "Not provided"} />
          <MetadataValue label="Visible text summary" value={page.visible_text_summary ?? "Not provided"} />
        </dl>
        {page.dom_inspection_error ? (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs leading-5 text-rose-800">
            <p className="font-semibold">DOM inspection error</p>
            <p className="mt-0.5 break-words">{page.dom_inspection_error}</p>
          </div>
        ) : null}
        <div className="mt-3">
          <h4 className="mb-2 text-xs font-semibold text-slate-700">
            Blocked resources ({blockedResources.length})
          </h4>
          {blockedResources.length > 0 ? (
            <ul className="list-disc space-y-1 pl-5 text-xs leading-5 text-slate-700">
              {blockedResources.map((resource, resourceIndex) => (
                <li key={`${resource}-${resourceIndex}`} className="break-words">{resource}</li>
              ))}
            </ul>
          ) : (
            <EmptyState>No blocked resource details were returned.</EmptyState>
          )}
        </div>
      </div>
    </details>
  );
}

function StringEvidenceList({ items, emptyMessage }: { items: string[]; emptyMessage: string }) {
  return items.length > 0 ? (
    <ul className="space-y-2">
      {items.map((item, index) => (
        <li
          key={`${item}-${index}`}
          className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2.5"
        >
          <span className="min-w-0 flex-1 break-words text-xs leading-5 text-slate-800">
            {item}
          </span>
          <ProvenanceBadge value="unknown" />
        </li>
      ))}
    </ul>
  ) : (
    <EmptyState>{emptyMessage}</EmptyState>
  );
}

function PageGroups<T>({
  pages,
  getItems,
  renderItem,
  label,
}: {
  pages: PageInfo[];
  getItems: (page: PageInfo) => T[];
  renderItem: (item: T, index: number) => ReactNode;
  label: string;
}) {
  const pagesWithItems = pages
    .map((page) => ({ page, items: getItems(page) }))
    .filter(({ items }) => items.length > 0);

  if (pagesWithItems.length === 0) {
    return <EmptyState>No {label.toLowerCase()} were returned for individual visited pages.</EmptyState>;
  }

  return (
    <div className="space-y-3">
      {pagesWithItems.map(({ page, items }, pageIndex) => (
        <div key={`${page.url}-${pageIndex}`}>
          <h4 className="mb-2 break-all text-xs font-semibold text-slate-700">
            {page.title ?? page.url}
          </h4>
          <div className="space-y-2">
            {items.map((item, index) => (
              <div key={`${page.url}-${index}`}>{renderItem(item, index)}</div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export function ExplorationEvidenceInspector({
  exploration,
}: ExplorationEvidenceInspectorProps) {
  const pages = exploration.pages ?? [];
  const navigation = exploration.navigation ?? [];
  const links = exploration.links ?? [];
  const buttons = exploration.buttons ?? [];
  const forms = exploration.forms ?? [];
  const interactiveElements = exploration.interactive_elements ?? [];
  const routes = exploration.discovered_routes ?? [];
  const pageSections = exploration.page_sections ?? [];
  const accessibilityNotes = exploration.accessibility_notes ?? [];
  const unavailable = exploration.unavailable_or_undiscovered ?? [];
  const pageLinks = pages.flatMap((page) => page.links ?? []);
  const pageButtons = pages.flatMap((page) => page.buttons ?? []);
  const pageForms = pages.flatMap((page) => page.forms ?? []);
  const pageInteractiveElements = pages.flatMap((page) => page.interactive_elements ?? []);
  const checkboxes = pages.flatMap((page) => page.checkbox_items ?? []);
  const headings = pages.flatMap((page) => page.heading_items ?? []);
  const pagesWithDescriptions = pages.filter(
    (page) => page.description || page.visible_text_summary,
  );
  const pageSectionCount =
    pageSections.length +
    pages.reduce(
      (count, page) => count + page.page_sections.length + page.heading_items.length,
      0,
    ) +
    pagesWithDescriptions.length;
  const issueCount =
    accessibilityNotes.length +
    unavailable.length +
    pages.reduce(
      (count, page) =>
        count +
        (page.dom_inspection_error ? 1 : 0) +
          Math.max(
            page.dom_blocked_requests_count > 0 ? 1 : 0,
            page.dom_blocked_resources?.length ?? 0,
          ),
      0,
    );
  const status = EXPLORATION_STATUS[exploration.status];

  return (
    <Card aria-labelledby="exploration-evidence-heading">
      <CardHeader>
        <div>
          <CardTitle id="exploration-evidence-heading">Detailed Exploration Evidence</CardTitle>
          <CardDescription>
            Evidence returned by this exploration. Discovered routes are not necessarily visited or inspected pages.
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <EvidenceSection title="Overview" count="Details">
          <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <MetadataValue label="Website title" value={exploration.title ?? "Not provided"} />
            <MetadataValue label="Target URL" value={exploration.url} />
            <div className="min-w-0">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Exploration status
              </dt>
              <dd className="mt-1"><Badge variant={status.variant}>{status.label}</Badge></dd>
            </div>
            <MetadataValue label="Exploration ID" value={exploration.exploration_id ?? "Not available"} />
            <MetadataValue
              label="Duration"
              value={exploration.duration_seconds === null ? "Not available" : `${exploration.duration_seconds} seconds`}
            />
            <MetadataValue
              label="Steps taken"
              value={exploration.steps_taken === null ? "Not available" : exploration.steps_taken.toString()}
            />
            <MetadataValue label="Authentication required" value={exploration.authentication_required ? "Yes" : "No"} />
          </dl>
          {exploration.exploration_summary ? (
            <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-3">
              <h4 className="text-xs font-semibold text-slate-700">Exploration summary</h4>
              <p className="mt-1 text-sm leading-6 text-slate-700">{exploration.exploration_summary}</p>
            </div>
          ) : (
            <div className="mt-4"><EmptyState>No exploration summary was returned.</EmptyState></div>
          )}
        </EvidenceSection>

        <EvidenceSection
          title="Visited Pages"
          count={pages.length}
          empty={pages.length === 0}
          emptyMessage="No visited pages were returned."
        >
          <div className="space-y-2">
            {pages.map((page, index) => (
              <PageEvidence key={`${page.url}-${index}`} page={page} index={index} />
            ))}
          </div>
        </EvidenceSection>

        <EvidenceSection
          title="Navigation and Links"
          count={navigation.length + links.length + pageLinks.length}
          empty={navigation.length + links.length + pageLinks.length === 0}
          emptyMessage="No navigation elements or links were returned."
        >
          <div className="space-y-4">
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Navigation elements ({navigation.length})</h4>
              {navigation.length > 0 ? (
                <div className="space-y-2">{navigation.map((link, index) => <LinkEvidence key={`nav-${index}`} link={link} />)}</div>
              ) : <EmptyState>No navigation elements were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Exploration links ({links.length})</h4>
              {links.length > 0 ? (
                <div className="space-y-2">{links.map((link, index) => <LinkEvidence key={`link-${index}`} link={link} />)}</div>
              ) : <EmptyState>No exploration-level links were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Links on visited pages ({pageLinks.length})</h4>
              <PageGroups
                pages={pages}
                getItems={(page) => page.links ?? []}
                renderItem={(item) => <LinkEvidence link={item} />}
                label="Links"
              />
            </div>
          </div>
        </EvidenceSection>

        <EvidenceSection
          title="Buttons and Forms"
          count={buttons.length + pageButtons.length + forms.length + pageForms.length}
          empty={buttons.length + pageButtons.length + forms.length + pageForms.length === 0}
          emptyMessage="No buttons or forms were returned."
        >
          <div className="space-y-4">
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Exploration buttons ({buttons.length})</h4>
              {buttons.length > 0 ? (
                <div className="space-y-2">{buttons.map((button, index) => <ButtonEvidence key={`button-${index}`} button={button} />)}</div>
              ) : <EmptyState>No exploration-level buttons were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Buttons on visited pages ({pageButtons.length})</h4>
              <PageGroups
                pages={pages}
                getItems={(page) => page.buttons ?? []}
                renderItem={(item) => <ButtonEvidence button={item} />}
                label="Buttons"
              />
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Exploration forms ({forms.length})</h4>
              {forms.length > 0 ? (
                <div className="space-y-2">{forms.map((form, index) => <FormEvidence key={`form-${index}`} form={form} />)}</div>
              ) : <EmptyState>No exploration-level forms were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Forms on visited pages ({pageForms.length})</h4>
              <PageGroups
                pages={pages}
                getItems={(page) => page.forms ?? []}
                renderItem={(item) => <FormEvidence form={item} />}
                label="Forms"
              />
            </div>
          </div>
        </EvidenceSection>

        <EvidenceSection
          title="Interactive Elements"
          count={interactiveElements.length + pageInteractiveElements.length + checkboxes.length}
          empty={interactiveElements.length + pageInteractiveElements.length + checkboxes.length === 0}
          emptyMessage="No interactive elements were returned."
        >
          <p className="mb-3 text-xs leading-5 text-slate-600">
            General interactive elements are returned as text only. Their element type, accessible name, selectors, and provenance are not separately available; provenance is therefore shown as unknown.
          </p>
          <div className="space-y-4">
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Exploration elements ({interactiveElements.length})</h4>
              <StringEvidenceList items={interactiveElements} emptyMessage="No exploration-level interactive elements were returned." />
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Elements on visited pages ({pageInteractiveElements.length})</h4>
              <div className="space-y-2">
                {pages.map((page, index) => (
                  <div key={`${page.url}-interactive-${index}`}>
                    {page.interactive_elements.length > 0 ? (
                      <>
                        <h5 className="mb-1 break-all text-xs font-medium text-slate-700">{page.title ?? page.url}</h5>
                        <StringEvidenceList items={page.interactive_elements} emptyMessage="" />
                      </>
                    ) : null}
                  </div>
                ))}
                {pageInteractiveElements.length === 0 ? <EmptyState>No per-page interactive elements were returned.</EmptyState> : null}
              </div>
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Structured checkboxes ({checkboxes.length})</h4>
              {checkboxes.length > 0 ? (
                <div className="space-y-2">
                  {pages.flatMap((page) =>
                    (page.checkbox_items ?? []).map((checkbox, index) => (
                      <article key={`${page.url}-checkbox-${index}`} className="rounded-lg border border-slate-200 bg-white p-3">
                        <p className="text-sm font-medium text-slate-900">{checkbox.label ?? "Checkbox label not provided"}</p>
                        <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                          <MetadataValue label="Selector" value={checkbox.selector ?? "Not provided"} />
                          <MetadataValue label="Element tag" value={checkbox.tag ?? "Not provided"} provenance={checkbox.tag_evidence} />
                          <MetadataValue label="DOM order" value={checkbox.order?.toString() ?? "Not provided"} provenance={checkbox.order_evidence} />
                          <MetadataValue label="Checked" value={<BooleanValue value={checkbox.checked} />} provenance={checkbox.checked_evidence} />
                          <MetadataValue label="Page URL" value={checkbox.page_url ?? page.url} />
                          <MetadataValue label="Label evidence" value="Unknown (not provided)" provenance="unknown" />
                        </dl>
                      </article>
                    )),
                  )}
                </div>
              ) : <EmptyState>No structured checkbox data was returned.</EmptyState>}
            </div>
          </div>
        </EvidenceSection>

        <EvidenceSection
          title="Discovered Routes"
          count={routes.length}
          empty={routes.length === 0}
          emptyMessage="No discovered routes were returned."
        >
          <p className="mb-3 text-xs leading-5 text-slate-600">
            Discovery does not mean a route was visited or inspected. Visited pages are listed separately above.
          </p>
          <ul className="space-y-2">
            {routes.map((route, index) => (
              <li key={`${route}-${index}`} className="break-all rounded-lg border border-slate-200 bg-white px-3 py-2.5 font-mono text-xs text-slate-800">
                {route}
              </li>
            ))}
          </ul>
        </EvidenceSection>

        <EvidenceSection
          title="Page Sections"
          count={pageSectionCount}
          empty={pageSectionCount === 0}
          emptyMessage="No page sections or structured headings were returned."
        >
          <p className="mb-3 text-xs leading-5 text-slate-600">
            Section strings do not include separate per-section descriptions or provenance. Page-level descriptions and structured heading metadata are shown where available.
          </p>
          <div className="space-y-4">
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Exploration sections ({pageSections.length})</h4>
              <StringEvidenceList items={pageSections} emptyMessage="No exploration-level page sections were returned." />
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Sections on visited pages</h4>
              {pages.some((page) => page.page_sections.length > 0) ? (
                <div className="space-y-3">
                  {pages.filter((page) => page.page_sections.length > 0).map((page, index) => (
                    <div key={`${page.url}-sections-${index}`}>
                      <h5 className="mb-1 break-all text-xs font-medium text-slate-700">{page.title ?? page.url}</h5>
                      <StringEvidenceList items={page.page_sections} emptyMessage="" />
                    </div>
                  ))}
                </div>
              ) : <EmptyState>No per-page section strings were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Page descriptions ({pagesWithDescriptions.length})</h4>
              {pagesWithDescriptions.length > 0 ? (
                <div className="space-y-2">
                  {pagesWithDescriptions.map((page, index) => (
                    <article key={`${page.url}-description-${index}`} className="rounded-lg border border-slate-200 bg-white p-3">
                      <h5 className="mb-2 break-all text-xs font-semibold text-slate-800">{page.title ?? page.url}</h5>
                      {page.description ? (
                        <p className="text-xs leading-5 text-slate-700">{page.description}</p>
                      ) : null}
                      {page.visible_text_summary ? (
                        <p className="mt-2 text-xs leading-5 text-slate-600">{page.visible_text_summary}</p>
                      ) : null}
                    </article>
                  ))}
                </div>
              ) : <EmptyState>No page descriptions or visible-text summaries were returned.</EmptyState>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Structured headings ({headings.length})</h4>
              {headings.length > 0 ? (
                <div className="space-y-2">{headings.map((heading, index) => <HeadingEvidence key={`${heading.page_url ?? "heading"}-${index}`} heading={heading} />)}</div>
              ) : <EmptyState>No structured heading metadata was returned.</EmptyState>}
            </div>
          </div>
        </EvidenceSection>

        <EvidenceSection title="Evidence Provenance" count={Object.keys(PROVENANCE).length}>
          <p className="mb-3 text-xs leading-5 text-slate-600">
            Provenance badges are shown beside the attributes they describe. Provider-reported and inferred values are not DOM-verified.
          </p>
          <ul className="space-y-2">
            {(Object.keys(PROVENANCE) as EvidenceProvenance[]).map((value) => (
              <li key={value} className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2.5">
                <ProvenanceBadge value={value} />
                <span className="text-xs leading-5 text-slate-700">{PROVENANCE[value].description}</span>
              </li>
            ))}
          </ul>
        </EvidenceSection>

        <EvidenceSection
          title="Inspection Issues"
          count={issueCount}
          empty={issueCount === 0}
          emptyMessage="No accessibility notes, unavailable information, DOM inspection errors, or blocked resource details were reported."
        >
          <div className="space-y-4">
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Accessibility notes ({accessibilityNotes.length})</h4>
              <StringEvidenceList items={accessibilityNotes} emptyMessage="No accessibility notes were returned." />
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">Unavailable or undiscovered ({unavailable.length})</h4>
              <StringEvidenceList items={unavailable} emptyMessage="No unavailable or undiscovered items were returned." />
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold text-slate-700">DOM inspection errors and blocked resources</h4>
              {pages.some(
                (page) =>
                  page.dom_inspection_error ||
                  page.dom_blocked_requests_count > 0 ||
                  page.dom_blocked_resources.length > 0,
              ) ? (
                <div className="space-y-2">
                  {pages.flatMap((page, index) => {
                    const hasIssues =
                      Boolean(page.dom_inspection_error) ||
                      page.dom_blocked_requests_count > 0 ||
                      page.dom_blocked_resources.length > 0;
                    if (!hasIssues) {
                      return [];
                    }
                    return (
                      <article key={`${page.url}-issues-${index}`} className="rounded-lg border border-slate-200 bg-white p-3">
                        <h5 className="break-all text-xs font-semibold text-slate-800">{page.title ?? page.url}</h5>
                        <p className="mt-0.5 break-all font-mono text-[11px] text-slate-500">{page.url}</p>
                        {page.dom_inspection_error ? (
                          <p className="mt-2 break-words text-xs leading-5 text-rose-800">
                            DOM error: {page.dom_inspection_error}
                          </p>
                        ) : null}
                        {page.dom_blocked_resources.length > 0 ? (
                          <div className="mt-2">
                            <p className="text-xs font-medium text-slate-700">
                              {page.dom_blocked_requests_count} blocked requests; resource details:
                            </p>
                            <ul className="mt-1 list-disc space-y-1 pl-5 text-xs leading-5 text-slate-700">
                              {page.dom_blocked_resources.map((resource, resourceIndex) => (
                                <li key={`${resource}-${resourceIndex}`} className="break-words">{resource}</li>
                              ))}
                            </ul>
                          </div>
                        ) : page.dom_blocked_requests_count > 0 ? (
                          <p className="mt-2 text-xs text-slate-700">
                            {page.dom_blocked_requests_count} blocked requests; no resource details were returned.
                          </p>
                        ) : null}
                      </article>
                    );
                  })}
                </div>
              ) : <EmptyState>No page-level DOM inspection issues were returned.</EmptyState>}
            </div>
          </div>
        </EvidenceSection>
      </CardContent>
    </Card>
  );
}
