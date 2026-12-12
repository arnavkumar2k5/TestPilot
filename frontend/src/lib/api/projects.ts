import { apiGet, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS } from "@/lib/api/config";
import type {
  PaginatedExplorationsResponse,
  PaginatedProjectsResponse,
  PaginationQuery,
  ProjectDetail,
} from "@/lib/types/testpilot";

export function listProjects(
  params?: PaginationQuery,
  options?: ApiRequestOptions,
): Promise<PaginatedProjectsResponse> {
  return apiGet<PaginatedProjectsResponse>("/api/projects", {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
    query: {
      limit: params?.limit,
      offset: params?.offset,
      ...options?.query,
    },
  });
}

export function getProject(
  projectId: string,
  options?: ApiRequestOptions,
): Promise<ProjectDetail> {
  return apiGet<ProjectDetail>(`/api/projects/${encodeURIComponent(projectId)}`, {
    timeoutMs: API_TIMEOUT_MS.READ,
    ...options,
  });
}

export function listProjectExplorations(
  projectId: string,
  params?: PaginationQuery,
  options?: ApiRequestOptions,
): Promise<PaginatedExplorationsResponse> {
  return apiGet<PaginatedExplorationsResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/explorations`,
    {
      timeoutMs: API_TIMEOUT_MS.READ,
      ...options,
      query: {
        limit: params?.limit,
        offset: params?.offset,
        ...options?.query,
      },
    },
  );
}
