import { apiGet, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type { DashboardSummaryResponse } from "@/lib/types/testpilot";

export function getDashboardSummary(
  options?: ApiRequestOptions,
): Promise<DashboardSummaryResponse> {
  return apiGet<DashboardSummaryResponse>("/api/dashboard/summary", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
  });
}
