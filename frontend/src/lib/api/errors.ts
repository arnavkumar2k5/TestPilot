import type {
  ExecutionPersistenceErrorDetail,
  ExecutionSummary,
  FastApiValidationErrorItem,
  PersistenceErrorCategory,
} from "@/lib/types/testpilot";

export type ApiErrorCategory =
  | PersistenceErrorCategory
  | "http_error"
  | "validation_error"
  | "network_error"
  | "timeout_error"
  | "aborted"
  | "parse_error";

export interface ApiErrorInit {
  message: string;
  status: number | null;
  category: ApiErrorCategory;
  endpoint: string;
  persisted?: boolean | null;
  executionSummary?: ExecutionSummary | null;
  validationErrors?: FastApiValidationErrorItem[];
  rawDetail?: unknown;
  cause?: unknown;
}

export class ApiError extends Error {
  readonly status: number | null;
  readonly category: ApiErrorCategory;
  readonly endpoint: string;
  readonly persisted: boolean | null;
  readonly executionSummary: ExecutionSummary | null;
  readonly validationErrors: FastApiValidationErrorItem[];
  readonly rawDetail: unknown;

  constructor(init: ApiErrorInit) {
    super(init.message, init.cause !== undefined ? { cause: init.cause } : undefined);
    this.name = "ApiError";
    this.status = init.status;
    this.category = init.category;
    this.endpoint = init.endpoint;
    this.persisted = init.persisted ?? null;
    this.executionSummary = init.executionSummary ?? null;
    this.validationErrors = init.validationErrors ?? [];
    this.rawDetail = init.rawDetail;
  }

  /** Snake_case alias preserving backend JSON field naming convenience. */
  get execution_summary(): ExecutionSummary | null {
    return this.executionSummary;
  }

  get hasUnpersistedExecutionSummary(): boolean {
    return this.persisted === false && this.executionSummary !== null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidationErrorItem(value: unknown): value is FastApiValidationErrorItem {
  if (!isRecord(value)) {
    return false;
  }
  return (
    Array.isArray(value.loc) &&
    typeof value.msg === "string" &&
    typeof value.type === "string"
  );
}

function isExecutionSummaryLike(value: unknown): value is ExecutionSummary {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.execution_id === "string" &&
    typeof value.exploration_id === "string" &&
    Array.isArray(value.results)
  );
}

function isPersistenceErrorDetail(value: unknown): value is ExecutionPersistenceErrorDetail {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.error === "string" &&
    typeof value.error_category === "string" &&
    typeof value.persisted === "boolean" &&
    isExecutionSummaryLike(value.execution_summary)
  );
}

function formatValidationErrors(items: FastApiValidationErrorItem[]): string {
  const parts = items.slice(0, 5).map((item) => {
    const locParts = item.loc
      .filter((segment, idx) => !(idx === 0 && (segment === "body" || segment === "query" || segment === "path")))
      .map(String);
    const field = locParts.join(".");
    return field ? `${field}: ${item.msg}` : item.msg;
  });
  if (items.length > 5) {
    parts.push(`(+${items.length - 5} more validation errors)`);
  }
  return parts.join("; ") || "Request validation failed.";
}

function normalizePersistenceCategory(raw: string): PersistenceErrorCategory {
  switch (raw) {
    case "lock_timeout":
    case "write_failure":
    case "validation_error":
    case "database_error":
    case "persistence_error":
      return raw;
    default:
      return "persistence_error";
  }
}

export function parseApiErrorResponse(
  status: number,
  statusText: string,
  rawBody: string,
  endpoint: string,
): ApiError {
  const fallbackMessage = statusText
    ? `Request failed with HTTP ${status} (${statusText}).`
    : `Request failed with HTTP ${status}.`;

  let parsed: unknown = null;
  if (rawBody.trim()) {
    try {
      parsed = JSON.parse(rawBody) as unknown;
    } catch {
      const snippet = rawBody.trim().slice(0, 300);
      return new ApiError({
        message: snippet || fallbackMessage,
        status,
        category: status === 422 ? "validation_error" : "http_error",
        endpoint,
        rawDetail: rawBody,
      });
    }
  }

  const detail = isRecord(parsed) && "detail" in parsed ? parsed.detail : parsed;

  if (isPersistenceErrorDetail(detail)) {
    return new ApiError({
      message: detail.error || fallbackMessage,
      status,
      category: normalizePersistenceCategory(detail.error_category),
      endpoint,
      persisted: detail.persisted,
      executionSummary: detail.execution_summary,
      rawDetail: detail,
    });
  }

  if (Array.isArray(detail)) {
    const validationItems = detail.filter(isValidationErrorItem);
    if (validationItems.length > 0) {
      return new ApiError({
        message: formatValidationErrors(validationItems),
        status,
        category: "validation_error",
        endpoint,
        validationErrors: validationItems,
        rawDetail: detail,
      });
    }
  }

  if (typeof detail === "string" && detail.trim()) {
    return new ApiError({
      message: detail.trim(),
      status,
      category: status === 422 ? "validation_error" : "http_error",
      endpoint,
      rawDetail: detail,
    });
  }

  if (isRecord(detail) && typeof detail.error === "string" && detail.error.trim()) {
    return new ApiError({
      message: detail.error.trim(),
      status,
      category:
        typeof detail.error_category === "string"
          ? normalizePersistenceCategory(detail.error_category)
          : status === 422
            ? "validation_error"
            : "http_error",
      endpoint,
      persisted: typeof detail.persisted === "boolean" ? detail.persisted : null,
      executionSummary: isExecutionSummaryLike(detail.execution_summary)
        ? detail.execution_summary
        : null,
      rawDetail: detail,
    });
  }

  return new ApiError({
    message: fallbackMessage,
    status,
    category: status === 422 ? "validation_error" : "http_error",
    endpoint,
    rawDetail: detail ?? rawBody,
  });
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}
