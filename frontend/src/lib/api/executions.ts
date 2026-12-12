import { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type {
  ExecutionDetail,
  ExecutionSummary,
  ListExecutionsQuery,
  PaginatedExecutionsResponse,
  TestExecutionRequest,
} from "@/lib/types/testpilot";

export function executeTests(
  payload: TestExecutionRequest,
  options?: ApiRequestOptions,
): Promise<ExecutionSummary> {
  return apiPost<ExecutionSummary, TestExecutionRequest>(
    "/api/tests/execute",
    payload,
    {
      timeoutMs: API_TIMEOUT_MS.LONG_RUNNING,
      ...options,
    },
  );
}

export function listExecutions(
  params?: ListExecutionsQuery,
  options?: ApiRequestOptions,
): Promise<PaginatedExecutionsResponse> {
  return apiGet<PaginatedExecutionsResponse>("/api/executions", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
    query: {
      project_id: params?.project_id,
      exploration_id: params?.exploration_id,
      status: params?.status,
      limit: params?.limit,
      offset: params?.offset,
      ...options?.query,
    },
  });
}

export function getExecution(
  executionId: string,
  options?: ApiRequestOptions,
): Promise<ExecutionDetail> {
  return apiGet<ExecutionDetail>(
    `/api/executions/${encodeURIComponent(executionId)}`,
    {
      timeoutMs: API_TIMEOUT_MS.READ,
      ...options,
    },
  );
}
