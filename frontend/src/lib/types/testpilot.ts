/**
 * TypeScript contracts mirroring backend Pydantic schemas (`backend/app/schemas/`).
 * Enum values, nullable fields, and field names match FastAPI JSON responses exactly.
 */

export type EvidenceProvenance =
  | "explicit_dom"
  | "provider_reported"
  | "inferred"
  | "unknown";

export type AccessibleNameSource =
  | "aria_labelledby"
  | "aria_label"
  | "dom_text"
  | "aria_snapshot"
  | "unknown";

export type DomInspectionStatus =
  | "not_run"
  | "completed"
  | "partial"
  | "failed"
  | "blocked"
  | "skipped";

export type HeadingLevel = "h1" | "h2" | "h3" | "h4" | "h5" | "h6";

export type LinkType = "internal" | "external" | "other";

export type ExplorationStatus = "completed" | "partial" | "failed";

export type TestCategory =
  | "functional"
  | "navigation"
  | "forms"
  | "authentication"
  | "ui"
  | "ui_ux"
  | "responsiveness"
  | "accessibility"
  | "performance"
  | "security"
  | "error_handling";

export type TestPriority = "low" | "medium" | "high" | "critical";

export type ExecutionReadiness =
  | "proposed_only"
  | "deterministic_executable"
  | "manual_setup_required"
  | "manual_review_required";

export type VerificationStatus = "proposed" | "passed" | "failed" | "blocked";

export type StepStatus = "passed" | "failed" | "blocked" | "skipped" | "error";

export type ExecutionStatus = "passed" | "failed" | "blocked" | "error";

export type StepErrorCategory =
  | "website_failure"
  | "automation_error"
  | "safety_blocked"
  | "ambiguous_element"
  | "unsupported_step"
  | "missing_assertion"
  | "unverified_expectation"
  | "missing_evidence";

export type FailureOrigin =
  | "none"
  | "website_failure"
  | "automation_error"
  | "blocked_precheck"
  | "blocked_ambiguous"
  | "blocked_safety";

export type FailureClassification =
  | "none"
  | "website_failure"
  | "unverified_expectation"
  | "ambiguous_selector"
  | "missing_evidence"
  | "automation_error"
  | "safety_blocked";

export type RegenerationMode = "evidence_only" | "gemini_assisted";

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };

export interface ApiRootResponse {
  message: string;
  service: string;
  version: string;
  docs: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  database_configured: boolean;
  gemini_configured: boolean;
  gemini_model: string;
  tinyfish_configured: boolean;
}

export interface FieldInfo {
  tag: string | null;
  tag_evidence: EvidenceProvenance;
  name: string | null;
  name_evidence: EvidenceProvenance;
  type: string | null;
  type_evidence: EvidenceProvenance;
  placeholder: string | null;
  placeholder_evidence: EvidenceProvenance;
  required: boolean | null;
  required_evidence: EvidenceProvenance;
  disabled: boolean | null;
  disabled_evidence: EvidenceProvenance;
  visible: boolean | null;
  visible_evidence: EvidenceProvenance;
}

export interface FormInfo {
  form_name: string | null;
  form_id: string | null;
  page_url: string | null;
  fields: FieldInfo[];
  submit_button_label: string | null;
  submit_button_tag: string | null;
  submit_button_type: string | null;
  submit_evidence: EvidenceProvenance;
  submission_performed: boolean;
}

export interface ButtonInfo {
  text: string | null;
  text_evidence: EvidenceProvenance;
  tag: string | null;
  tag_evidence: EvidenceProvenance;
  button_type: string | null;
  button_type_evidence: EvidenceProvenance;
  element_type: string | null;
  form_name: string | null;
  location_or_context: string | null;
}

export interface LinkInfo {
  text: string | null;
  text_evidence: EvidenceProvenance;
  url: string | null;
  href_evidence: EvidenceProvenance;
  link_type: LinkType;
  page_url: string | null;
}

export interface HeadingInfo {
  text: string;
  tag: HeadingLevel | null;
  element_tag: string | null;
  is_aria_heading: boolean;
  aria_level: number | null;
  accessible_name: string | null;
  accessible_name_evidence: EvidenceProvenance;
  accessible_name_source: AccessibleNameSource;
  page_url: string | null;
  tag_evidence: EvidenceProvenance;
}

export interface CheckboxInfo {
  tag: string | null;
  tag_evidence: EvidenceProvenance;
  order: number | null;
  order_evidence: EvidenceProvenance;
  label: string | null;
  selector: string | null;
  checked: boolean | null;
  checked_evidence: EvidenceProvenance;
  page_url: string | null;
}

export interface PageInfo {
  url: string;
  title: string | null;
  headings: string[];
  heading_items: HeadingInfo[];
  description: string | null;
  visible_text_summary: string | null;
  links: LinkInfo[];
  buttons: ButtonInfo[];
  forms: FormInfo[];
  interactive_elements: string[];
  checkbox_items: CheckboxInfo[];
  inputs: FieldInfo[];
  page_sections: string[];
  dom_inspection_status: DomInspectionStatus;
  dom_inspection_error: string | null;
  dom_blocked_requests_count: number;
  dom_blocked_resources: string[];
  dom_server_ip: string | null;
}

export interface WebsiteExploration {
  exploration_id: string | null;
  url: string;
  title: string | null;
  description: string | null;
  pages: PageInfo[];
  navigation: LinkInfo[];
  links: LinkInfo[];
  buttons: ButtonInfo[];
  forms: FormInfo[];
  interactive_elements: string[];
  page_sections: string[];
  discovered_routes: string[];
  exploration_summary: string | null;
  inspection_performed: boolean;
  status: ExplorationStatus;
  authentication_required: boolean;
  accessibility_notes: string[];
  unavailable_or_undiscovered: string[];
  run_id: string | null;
  steps_taken: number | null;
  duration_seconds: number | null;
}

export interface WebsiteRequest {
  url: string;
  scope?: string;
}

export interface GenerateFromExplorationRequest {
  exploration_id: string;
  scope?: string | null;
}

export interface TestCase {
  test_id: string;
  name: string;
  title: string;
  description: string;
  page_url: string | null;
  category: TestCategory;
  priority: TestPriority;
  preconditions: string[];
  steps: string[];
  expected_result: string;
  locator_hints: string[];
  execution_readiness: ExecutionReadiness;
  manual_review_required: boolean;
  manual_review_reason: string | null;
  verification_status: VerificationStatus;
  referenced_elements: string[];
  verification_instructions: string | null;
  assumptions: string[];
}

export interface TestPlan {
  exploration_id: string | null;
  url: string;
  scope: string;
  model: string;
  inspection_performed: boolean;
  exploration_status: ExplorationStatus | null;
  status: "proposed";
  disclaimer: string;
  summary: string;
  test_cases: TestCase[];
}

export interface InspectAndGenerateResponse {
  success: boolean;
  exploration_id: string | null;
  exploration: WebsiteExploration | null;
  test_plan: TestPlan | null;
  error: string | null;
}

export interface TestExecutionRequest {
  exploration_id: string;
  test_ids: string[];
}

export interface TestStepResult {
  step_number: number;
  instruction: string;
  action: string;
  target: string | null;
  status: StepStatus;
  expected: string | null;
  actual: string | null;
  duration_ms: number;
  error: string | null;
  error_category: StepErrorCategory | null;
}

export interface TestExecutionResult {
  test_id: string;
  title: string;
  page_url: string | null;
  execution_readiness: ExecutionReadiness;
  executed: boolean;
  attempted: boolean;
  completed: boolean;
  status: ExecutionStatus;
  verification_status: VerificationStatus;
  duration_ms: number;
  step_results: TestStepResult[];
  executed_assertions: string[];
  skipped_or_unsupported_assertions: string[];
  actual_summary: string | null;
  expected_summary: string | null;
  screenshot_path: string | null;
  screenshot_error: string | null;
  error_details: string | null;
  failure_origin: FailureOrigin;
  failure_classification: FailureClassification;
}

export interface ExecutionSummary {
  execution_id: string;
  exploration_id: string;
  url: string;
  requested_test_ids: string[];
  total_requested: number;
  attempted_count: number;
  completed_count: number;
  executed_count: number;
  passed_count: number;
  failed_count: number;
  assertion_failure_count: number;
  blocked_count: number;
  automation_error_count: number;
  executed_assertions_count: number;
  skipped_or_unsupported_assertions_count: number;
  event_loop_class: string | null;
  total_duration_ms: number;
  results: TestExecutionResult[];
}

export interface RegenerateBlockedTestsRequest {
  test_plan_id: string;
  exploration_id?: string | null;
  execution_id?: string | null;
  test_ids?: string[] | null;
  mode?: RegenerationMode;
  regenerate_passed?: boolean;
}

export interface RegenerateBlockedTestsResponse {
  test_plan_id: string;
  exploration_id: string;
  mode: RegenerationMode;
  targeted_test_ids: string[];
  regenerated_test_ids: string[];
  preserved_passed_test_ids: string[];
  unchanged_test_ids: string[];
  test_plan: TestPlan;
}

export interface ProjectSummary {
  id: string;
  name: string;
  base_url: string;
  normalized_origin: string;
  hostname: string;
  explorations_count: number;
  test_plans_count: number;
  executions_count: number;
  created_at: string;
  updated_at: string;
}

export type ProjectDetail = ProjectSummary;

export interface ExplorationSummaryItem {
  id: string;
  project_id: string;
  exploration_id: string;
  url: string;
  scope: string;
  status: string;
  inspection_performed: boolean;
  authentication_required: boolean;
  pages_count: number;
  links_count: number;
  forms_count: number;
  run_id: string | null;
  steps_taken: number | null;
  duration_seconds: number | null;
  created_at: string;
  updated_at: string;
}

export interface ExplorationDetail extends ExplorationSummaryItem {
  exploration: WebsiteExploration;
}

export interface TestPlanSummaryItem {
  id: string;
  project_id: string;
  exploration_record_id: string | null;
  exploration_id: string | null;
  url: string;
  scope: string;
  model: string;
  inspection_performed: boolean;
  exploration_status: string | null;
  status: string;
  summary: string;
  test_cases_count: number;
  created_at: string;
  updated_at: string;
}

export interface TestPlanDetail extends TestPlanSummaryItem {
  test_plan: TestPlan;
}

export interface EvidenceMetadataItem {
  id: string;
  project_id: string;
  exploration_record_id: string | null;
  execution_record_id: string | null;
  test_id: string | null;
  evidence_type: string;
  provenance: string;
  page_url: string | null;
  artifact_path: string | null;
  mime_type: string | null;
  file_size_bytes: number | null;
  metadata_payload: Record<string, JsonValue>;
  created_at: string;
  /** Client-derived backend content URL for persisted failure screenshots; never built from artifact_path. */
  screenshot_content_url?: string | null;
}

export interface ExecutionHistoryItem {
  id: string;
  project_id: string;
  exploration_record_id: string;
  test_plan_record_id: string | null;
  execution_id: string;
  exploration_id: string;
  url: string;
  status: string;
  requested_test_ids: string[];
  total_requested: number;
  attempted_count: number;
  completed_count: number;
  executed_count: number;
  passed_count: number;
  failed_count: number;
  assertion_failure_count: number;
  blocked_count: number;
  automation_error_count: number;
  executed_assertions_count: number;
  skipped_or_unsupported_assertions_count: number;
  event_loop_class: string | null;
  total_duration_ms: number;
  created_at: string;
  updated_at: string;
}

export interface DashboardExecutionRunCounts {
  passed: number;
  failed: number;
  blocked: number;
  partial: number;
  error: number;
  other: number;
}

export interface DashboardTestCaseOutcomeCounts {
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  error: number;
  other: number;
}

export interface DashboardSummaryResponse {
  total_projects: number;
  total_explorations: number;
  total_test_plans: number;
  total_test_cases: number;
  total_executions: number;
  execution_runs_by_status: DashboardExecutionRunCounts;
  test_case_outcomes: DashboardTestCaseOutcomeCounts;
  recent_explorations: ExplorationSummaryItem[];
  recent_executions: ExecutionHistoryItem[];
}

export interface ExecutionDetail extends ExecutionHistoryItem {
  summary: ExecutionSummary;
  evidence: EvidenceMetadataItem[];
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export type PaginatedProjectsResponse = PaginatedResponse<ProjectSummary>;
export type PaginatedExplorationsResponse = PaginatedResponse<ExplorationSummaryItem>;
export type PaginatedTestPlansResponse = PaginatedResponse<TestPlanSummaryItem>;
export type PaginatedExecutionsResponse = PaginatedResponse<ExecutionHistoryItem>;

export interface PaginationQuery {
  limit?: number;
  offset?: number;
}

export interface ListTestPlansQuery extends PaginationQuery {
  project_id?: string;
  exploration_id?: string;
}

export interface ListExplorationsQuery extends PaginationQuery {
  project_id?: string;
  status?: string;
}

export interface ListExecutionsQuery extends PaginationQuery {
  project_id?: string;
  exploration_id?: string;
  status?: string;
}

export interface FastApiValidationErrorItem {
  loc: Array<string | number>;
  msg: string;
  type: string;
  input?: unknown;
}

export type PersistenceErrorCategory =
  | "lock_timeout"
  | "write_failure"
  | "validation_error"
  | "database_error"
  | "persistence_error";

export interface ExecutionPersistenceErrorDetail {
  error: string;
  error_category: PersistenceErrorCategory;
  persisted: boolean;
  execution_summary: ExecutionSummary;
}
