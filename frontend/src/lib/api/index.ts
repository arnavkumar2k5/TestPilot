export {
  API_TIMEOUT_MS,
  DEFAULT_API_BASE_URL,
  buildApiUrl,
  getApiBaseUrl,
  type ApiQueryParams,
  type ApiQueryValue,
} from "@/lib/api/config";
export {
  ApiError,
  isApiError,
  parseApiErrorResponse,
  type ApiErrorCategory,
  type ApiErrorInit,
} from "@/lib/api/errors";
export { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
export { getApiRoot, getHealth } from "@/lib/api/health";
export { getDashboardSummary } from "@/lib/api/dashboard";
export {
  getProject,
  listProjectExplorations,
  listProjects,
} from "@/lib/api/projects";
export {
  getExploration,
  listExplorations,
  runExploration,
} from "@/lib/api/explorations";
export {
  generateTestPlan,
  generateTestsFromExploration,
  getTestPlan,
  inspectAndGenerateTests,
  listTestPlans,
  regenerateBlockedTests,
} from "@/lib/api/testPlans";
export {
  attachExecutionEvidenceUrls,
  buildExecutionEvidenceContentUrl,
  executeTests,
  getExecution,
  isRetrievableScreenshotEvidence,
  listExecutions,
} from "@/lib/api/executions";
