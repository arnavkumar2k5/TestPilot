import { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type {
  ExplorationDetail,
  ListExplorationsQuery,
  PaginatedExplorationsResponse,
  WebsiteExploration,
  WebsiteRequest,
} from "@/lib/types/testpilot";

export function listExplorations(
  params?: ListExplorationsQuery,
  options?: ApiRequestOptions,
): Promise<PaginatedExplorationsResponse> {
  return apiGet<PaginatedExplorationsResponse>("/api/explorations", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
    query: {
      project_id: params?.project_id,
      status: params?.status,
      limit: params?.limit,
      offset: params?.offset,
      ...options?.query,
    },
  });
}

export function runExploration(
  payload: WebsiteRequest,
  options?: ApiRequestOptions,
): Promise<WebsiteExploration> {
  return apiPost<WebsiteExploration, WebsiteRequest>(
    "/api/explorations/run",
    payload,
    {
      timeoutMs: API_TIMEOUT_MS.LONG_RUNNING,
      ...options,
    },
  );
}

export function getExploration(
  explorationId: string,
  options?: ApiRequestOptions,
): Promise<ExplorationDetail> {
  return apiGet<ExplorationDetail>(
    `/api/explorations/${encodeURIComponent(explorationId)}`,
    {
      timeoutMs: API_TIMEOUT_MS.READ,
      ...options,
    },
  );
}
