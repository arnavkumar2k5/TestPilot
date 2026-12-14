import { isApiError, type ApiError } from "@/lib/api/errors";
import type {
  PaginatedTestPlansResponse,
  TestPlanSummaryItem,
} from "@/lib/types/testpilot";

export interface ExplorationDetailError {
  title: string;
  message: string;
  status: number | null;
  category: ApiError["category"] | null;
}

export type LinkedTestPlanStatus =
  | "loading"
  | "known_none"
  | "known_exists"
  | "lookup_error";

export interface LinkedTestPlanState {
  status: LinkedTestPlanStatus;
  plan: TestPlanSummaryItem | null;
  errorMessage: string | null;
}

export interface LinkedTestPlanLookupInput {
  loading: boolean;
  response?: Pick<PaginatedTestPlansResponse, "items" | "total"> | null;
  error?: unknown;
}

export interface GenerationGuardInput {
  linkedPlanStatus: LinkedTestPlanStatus | "unknown";
  overwriteConfirmed: boolean;
  hasExplorationId?: boolean;
  isGenerating?: boolean;
  isExecuting?: boolean;
}

export type GenerationBlockedReason =
  | "missing_exploration_id"
  | "lookup_loading"
  | "lookup_error"
  | "lookup_unknown"
  | "overwrite_confirmation_required"
  | "operation_in_progress";

export interface GenerationGuardResult {
  allowed: boolean;
  requiresOverwriteConfirmation: boolean;
  blockedReason: GenerationBlockedReason | null;
  helperMessage: string | null;
}

export function formatExplorationDetailError(
  error: unknown,
): ExplorationDetailError {
  if (isApiError(error)) {
    if (error.status === 404) {
      return {
        title: "Saved exploration not found",
        message: "No saved exploration matches this exploration identifier.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Exploration cannot be inspected",
        message:
          "The exploration identifier is invalid, or this saved exploration ended in a failed or incomplete state and cannot be inspected or used for test generation.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 503) {
      return {
        title: "Saved exploration unavailable",
        message:
          "PostgreSQL is not configured or the database is unavailable. Saved exploration details require a working PostgreSQL connection.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error") {
      return {
        title: "Exploration request timed out",
        message:
          "The backend took too long to retrieve this exploration. Try again.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "network_error") {
      return {
        title: "Backend unavailable",
        message:
          "Could not reach the backend. Check your connection and try again.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "parse_error") {
      return {
        title: "Saved exploration unavailable",
        message:
          "The backend returned an unexpected response while retrieving this exploration. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status !== null && error.status >= 500) {
      return {
        title: "Saved exploration unavailable",
        message:
          "The backend encountered a server error while retrieving this exploration. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "Saved exploration unavailable",
      message:
        "The saved exploration request could not be completed. Try again.",
      status: error.status,
      category: error.category,
    };
  }

  return {
    title: "Saved exploration unavailable",
    message:
      "An unexpected error occurred while retrieving this saved exploration.",
    status: null,
    category: null,
  };
}

export function formatLinkedPlanLookupError(error: unknown): string {
  if (isApiError(error)) {
    if (error.status === 503) {
      return "PostgreSQL is unavailable, so existing test plan status could not be checked.";
    }
    if (error.category === "timeout_error") {
      return "Checking for an existing test plan timed out. Refresh status before generating.";
    }
    if (error.category === "network_error") {
      return "Could not reach the backend to check whether a test plan already exists.";
    }
    if (error.status === 422 || error.category === "validation_error") {
      return "Existing test plan status could not be checked because the exploration identifier was rejected.";
    }
    if (error.status !== null && error.status >= 500) {
      return "The backend could not check whether a test plan already exists. Refresh and try again.";
    }
  }

  return "Could not verify whether a saved test plan already exists for this exploration.";
}

export function deriveLinkedTestPlanState(
  input: LinkedTestPlanLookupInput,
): LinkedTestPlanState {
  if (input.loading) {
    return {
      status: "loading",
      plan: null,
      errorMessage: null,
    };
  }

  if (input.error !== undefined && input.error !== null) {
    return {
      status: "lookup_error",
      plan: null,
      errorMessage: formatLinkedPlanLookupError(input.error),
    };
  }

  if (input.response) {
    const { items, total } = input.response;
    const firstPlan = items[0] ?? null;
    if (
      items.length > 0 &&
      firstPlan !== null &&
      Number.isInteger(total) &&
      total >= items.length
    ) {
      return {
        status: "known_exists",
        plan: firstPlan,
        errorMessage: null,
      };
    }

    if (items.length === 0 && total === 0) {
      return {
        status: "known_none",
        plan: null,
        errorMessage: null,
      };
    }
  }

  return {
    status: "lookup_error",
    plan: null,
    errorMessage:
      "Linked test plan status could not be verified. Refresh before generating tests.",
  };
}

export function requiresOverwriteConfirmation(
  status: LinkedTestPlanStatus | "unknown",
): boolean {
  return status === "known_exists";
}

export function evaluateGenerationGuard(
  input: GenerationGuardInput,
): GenerationGuardResult {
  if (input.hasExplorationId === false) {
    return {
      allowed: false,
      requiresOverwriteConfirmation: false,
      blockedReason: "missing_exploration_id",
      helperMessage:
        "A saved exploration ID is required before generating test cases.",
    };
  }

  if (input.isGenerating || input.isExecuting) {
    return {
      allowed: false,
      requiresOverwriteConfirmation: requiresOverwriteConfirmation(
        input.linkedPlanStatus,
      ),
      blockedReason: "operation_in_progress",
      helperMessage:
        "Wait for the active generation or execution operation to finish.",
    };
  }

  switch (input.linkedPlanStatus) {
    case "loading":
      return {
        allowed: false,
        requiresOverwriteConfirmation: false,
        blockedReason: "lookup_loading",
        helperMessage:
          "Checking whether a saved test plan already exists for this exploration...",
      };
    case "lookup_error":
      return {
        allowed: false,
        requiresOverwriteConfirmation: false,
        blockedReason: "lookup_error",
        helperMessage:
          "Existing test plan status could not be verified. Refresh linked-plan status before generating to avoid an unwarned overwrite.",
      };
    case "known_exists":
      if (!input.overwriteConfirmed) {
        return {
          allowed: false,
          requiresOverwriteConfirmation: true,
          blockedReason: "overwrite_confirmation_required",
          helperMessage:
            "A saved test plan already exists for this exploration. Confirm overwrite before generating a new full plan.",
        };
      }
      return {
        allowed: true,
        requiresOverwriteConfirmation: true,
        blockedReason: null,
        helperMessage: null,
      };
    case "known_none":
      return {
        allowed: true,
        requiresOverwriteConfirmation: false,
        blockedReason: null,
        helperMessage: null,
      };
    default:
      return {
        allowed: false,
        requiresOverwriteConfirmation: false,
        blockedReason: "lookup_unknown",
        helperMessage:
          "Existing test plan status is unknown. Refresh linked-plan status before generating.",
      };
  }
}

export function formatOptionalInteger(
  value: number | null | undefined,
  fallback = "Not available",
): string {
  if (
    value === null ||
    value === undefined ||
    typeof value !== "number" ||
    !Number.isFinite(value)
  ) {
    return fallback;
  }

  return String(Math.trunc(value));
}

export function formatOptionalMetadataText(
  value: string | null | undefined,
  fallback = "Not available",
): string {
  if (typeof value !== "string") {
    return fallback;
  }
  const trimmed = value.trim();
  return trimmed === "" ? fallback : trimmed;
}
