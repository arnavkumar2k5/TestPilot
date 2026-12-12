import { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type {
  GenerateFromExplorationRequest,
  InspectAndGenerateResponse,
  ListTestPlansQuery,
  PaginatedTestPlansResponse,
  RegenerateBlockedTestsRequest,
  RegenerateBlockedTestsResponse,
  TestPlan,
  TestPlanDetail,
  WebsiteRequest,
} from "@/lib/types/testpilot";

export function generateTestPlan(
  payload: WebsiteRequest,
  options?: ApiRequestOptions,
): Promise<TestPlan> {
  return apiPost<TestPlan, WebsiteRequest>("/api/tests/generate", payload, {
    timeoutMs: API_TIMEOUT_MS.GENERATION,
    ...options,
  });
}

export function inspectAndGenerateTests(
  payload: WebsiteRequest,
  options?: ApiRequestOptions,
): Promise<InspectAndGenerateResponse> {
  return apiPost<InspectAndGenerateResponse, WebsiteRequest>(
    "/api/tests/inspect-and-generate",
    payload,
    {
      timeoutMs: API_TIMEOUT_MS.LONG_RUNNING,
      ...options,
    },
  );
}

export function generateTestsFromExploration(
  payload: GenerateFromExplorationRequest,
  options?: ApiRequestOptions,
): Promise<InspectAndGenerateResponse> {
  return apiPost<InspectAndGenerateResponse, GenerateFromExplorationRequest>(
    "/api/tests/generate-from-exploration",
    payload,
    {
      timeoutMs: API_TIMEOUT_MS.GENERATION,
      ...options,
    },
  );
}

export function regenerateBlockedTests(
  payload: RegenerateBlockedTestsRequest,
  options?: ApiRequestOptions,
): Promise<RegenerateBlockedTestsResponse> {
  const defaultTimeout =
    payload.mode === "gemini_assisted"
      ? API_TIMEOUT_MS.GENERATION
      : API_TIMEOUT_MS.READ;

  return apiPost<RegenerateBlockedTestsResponse, RegenerateBlockedTestsRequest>(
    "/api/tests/regenerate-blocked",
    payload,
    {
      timeoutMs: defaultTimeout,
      ...options,
    },
  );
}

export function listTestPlans(
  params?: ListTestPlansQuery,
  options?: ApiRequestOptions,
): Promise<PaginatedTestPlansResponse> {
  return apiGet<PaginatedTestPlansResponse>("/api/test-plans", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
    query: {
      project_id: params?.project_id,
      exploration_id: params?.exploration_id,
      limit: params?.limit,
      offset: params?.offset,
      ...options?.query,
    },
  });
}

export function getTestPlan(
  planId: string,
  options?: ApiRequestOptions,
): Promise<TestPlanDetail> {
  return apiGet<TestPlanDetail>(`/api/test-plans/${encodeURIComponent(planId)}`, {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
  });
}
