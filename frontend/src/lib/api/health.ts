import { apiGet, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type { ApiRootResponse, HealthResponse } from "@/lib/types/testpilot";

export function getApiRoot(options?: ApiRequestOptions): Promise<ApiRootResponse> {
  return apiGet<ApiRootResponse>("/", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
  });
}

export function getHealth(options?: ApiRequestOptions): Promise<HealthResponse> {
  return apiGet<HealthResponse>("/health", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
  });
}
