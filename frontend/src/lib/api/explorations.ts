import { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type {
  ExplorationDetail,
  WebsiteExploration,
  WebsiteRequest,
} from "@/lib/types/testpilot";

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
