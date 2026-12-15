import {
  buildExecutionEvidenceContentUrl,
  isRetrievableScreenshotEvidence,
} from "@/lib/api/executions";
import type {
  EvidenceMetadataItem,
  ExecutionSummary,
  TestExecutionResult,
} from "@/lib/types/testpilot";

export interface ResolvedScreenshotItem {
  evidenceId: string;
  url: string;
  alt: string;
  fileSizeBytes: number | null;
  pageUrl: string | null;
}

export type TestScreenshotDisplayState =
  | { kind: "available"; items: ResolvedScreenshotItem[] }
  | { kind: "capture_error"; message: string }
  | { kind: "loading" }
  | { kind: "unpersisted" }
  | { kind: "unavailable"; reason: "lookup_failed" | "missing_evidence" }
  | { kind: "none" };

export interface ResolveTestScreenshotInput {
  executionId: string;
  persisted: boolean;
  result: TestExecutionResult;
  evidence?: EvidenceMetadataItem[] | null;
  evidenceLoading?: boolean;
  evidenceLookupFailed?: boolean;
}

export function shouldFetchExecutionEvidenceForScreenshots(
  summary: ExecutionSummary,
  options: { persisted: boolean },
): boolean {
  if (!options.persisted) {
    return false;
  }
  return (summary.results ?? []).some((result) =>
    Boolean(result.screenshot_path?.trim()),
  );
}

export function resolveEvidenceScreenshotUrl(
  executionId: string,
  evidence: EvidenceMetadataItem,
  options: { persisted?: boolean } = {},
): string | null {
  if (options.persisted === false) {
    return null;
  }
  if (!isRetrievableScreenshotEvidence(evidence)) {
    return null;
  }
  if (evidence.screenshot_content_url === null) {
    return null;
  }
  return buildExecutionEvidenceContentUrl(executionId, evidence.id);
}

export function buildScreenshotAltText(
  result: Pick<TestExecutionResult, "test_id" | "title">,
  index = 0,
  total = 1,
): string {
  const cleanId = result.test_id.trim() || "test";
  const cleanTitle = result.title.trim();
  const base = cleanTitle
    ? `Failure screenshot for ${cleanId}: ${cleanTitle}`
    : `Failure screenshot for ${cleanId}`;
  return total > 1 ? `${base} (${index + 1} of ${total})` : base;
}

export function formatEvidenceFileSize(fileSizeBytes: number | null): string {
  if (
    fileSizeBytes === null ||
    !Number.isFinite(fileSizeBytes) ||
    fileSizeBytes < 0
  ) {
    return "Size unavailable";
  }
  if (fileSizeBytes < 1024) {
    return `${fileSizeBytes} bytes`;
  }
  if (fileSizeBytes < 1024 * 1024) {
    return `${(fileSizeBytes / 1024).toFixed(1)} KB`;
  }
  return `${(fileSizeBytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function resolveTestScreenshotState({
  executionId,
  persisted,
  result,
  evidence = null,
  evidenceLoading = false,
  evidenceLookupFailed = false,
}: ResolveTestScreenshotInput): TestScreenshotDisplayState {
  const matchingEvidence = (evidence ?? []).filter(
    (item) => item.test_id === result.test_id,
  );

  if (persisted) {
    const validRecords: Array<{
      item: EvidenceMetadataItem;
      url: string;
    }> = [];
    for (const item of matchingEvidence) {
      const url = resolveEvidenceScreenshotUrl(executionId, item, {
        persisted: true,
      });
      if (url) {
        validRecords.push({ item, url });
      }
    }

    if (validRecords.length > 0) {
      return {
        kind: "available",
        items: validRecords.map(({ item, url }, index) => ({
          evidenceId: item.id,
          url,
          alt: buildScreenshotAltText(result, index, validRecords.length),
          fileSizeBytes: item.file_size_bytes,
          pageUrl: item.page_url,
        })),
      };
    }
  }

  if (result.screenshot_error?.trim()) {
    return {
      kind: "capture_error",
      message: result.screenshot_error.trim(),
    };
  }

  const hasCapturedScreenshotPath = Boolean(result.screenshot_path?.trim());

  if (!persisted) {
    return hasCapturedScreenshotPath
      ? { kind: "unpersisted" }
      : { kind: "none" };
  }

  if (evidenceLoading && hasCapturedScreenshotPath) {
    return { kind: "loading" };
  }

  if (evidenceLookupFailed && hasCapturedScreenshotPath) {
    return { kind: "unavailable", reason: "lookup_failed" };
  }

  const hasNonRetrievableScreenshotEvidence = matchingEvidence.some(
    (item) => item.evidence_type === "failure_screenshot",
  );
  if (hasCapturedScreenshotPath || hasNonRetrievableScreenshotEvidence) {
    return { kind: "unavailable", reason: "missing_evidence" };
  }

  return { kind: "none" };
}

export function isEvidenceDisplayedInTestResults(
  executionId: string,
  summary: ExecutionSummary,
  evidence: EvidenceMetadataItem,
): boolean {
  if (!evidence.test_id) {
    return false;
  }
  const hasMatchingResult = (summary.results ?? []).some(
    (result) => result.test_id === evidence.test_id,
  );
  if (!hasMatchingResult) {
    return false;
  }
  return (
    resolveEvidenceScreenshotUrl(executionId, evidence, { persisted: true }) !==
    null
  );
}

export function resolveImagePreviewLoadState(
  src: string,
  failedSrc: string | null,
  initialLoadFailed = false,
): "ready" | "error" {
  if (initialLoadFailed || failedSrc === src) {
    return "error";
  }
  return "ready";
}

export function getImageLoadErrorMessage(): string {
  return "Failure screenshot preview could not be loaded. The image artifact may be missing or unavailable.";
}
