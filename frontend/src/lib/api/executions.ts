import { apiGet, apiPost, type ApiRequestOptions } from "@/lib/api/client";
import { API_TIMEOUT_MS, buildApiUrl } from "@/lib/api/config";
import type {
  EvidenceMetadataItem,
  ExecutionDetail,
  ExecutionSummary,
  ListExecutionsQuery,
  PaginatedExecutionsResponse,
  TestExecutionRequest,
} from "@/lib/types/testpilot";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isValidExecutionIdentifier(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed || trimmed === "." || trimmed === "..") {
    return false;
  }
  return !trimmed.includes("/") && !trimmed.includes("\\") && !trimmed.includes("..");
}

export function buildExecutionEvidenceContentUrl(
  executionId: string,
  evidenceId: string,
): string | null {
  const cleanedExec = executionId.trim();
  const cleanedEvidence = evidenceId.trim();
  if (!isValidExecutionIdentifier(cleanedExec) || !UUID_REGEX.test(cleanedEvidence)) {
    return null;
  }
  return buildApiUrl(
    `/api/executions/${encodeURIComponent(cleanedExec)}/evidence/${encodeURIComponent(cleanedEvidence)}/content`,
  );
}

export function isRetrievableScreenshotEvidence(
  evidence: EvidenceMetadataItem,
): boolean {
  return (
    evidence.evidence_type === "failure_screenshot" &&
    (evidence.mime_type ?? "").trim().toLowerCase() === "image/png" &&
    Boolean(evidence.execution_record_id?.trim())
  );
}

export function attachExecutionEvidenceUrls(
  executionId: string,
  evidence: EvidenceMetadataItem[],
  options: { persisted?: boolean } = {},
): EvidenceMetadataItem[] {
  const persisted = options.persisted ?? true;
  return evidence.map((item) => {
    const url =
      persisted && isRetrievableScreenshotEvidence(item)
        ? buildExecutionEvidenceContentUrl(executionId, item.id)
        : null;
    return {
      ...item,
      screenshot_content_url: url,
    };
  });
}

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

export async function getExecution(
  executionId: string,
  options?: ApiRequestOptions,
): Promise<ExecutionDetail> {
  const detail = await apiGet<ExecutionDetail>(
    `/api/executions/${encodeURIComponent(executionId)}`,
    {
      timeoutMs: API_TIMEOUT_MS.READ,
      ...options,
    },
  );
  return {
    ...detail,
    evidence: attachExecutionEvidenceUrls(
      detail.execution_id,
      detail.evidence ?? [],
    ),
  };
}
