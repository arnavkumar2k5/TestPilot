import type { BadgeVariant } from "@/components/ui/Badge";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type {
  ExplorationStatus,
  ListExplorationsQuery,
  PaginatedExplorationsResponse,
} from "@/lib/types/testpilot";

export const EXPLORATIONS_PAGE_SIZE = 20;
export const MIN_EXPLORATIONS_PAGE_LIMIT = 1;
export const MAX_EXPLORATIONS_PAGE_LIMIT = 100;

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type ExplorationStatusFilter = "all" | ExplorationStatus;

export interface ExplorationStatusFilterOption {
  value: ExplorationStatusFilter;
  label: string;
}

export const EXPLORATION_STATUS_FILTER_OPTIONS: readonly ExplorationStatusFilterOption[] =
  [
    { value: "all", label: "All" },
    { value: "completed", label: "Completed" },
    { value: "partial", label: "Partial" },
    { value: "failed", label: "Failed" },
  ] as const;

export interface BuildListExplorationsQueryInput {
  projectId?: string | null;
  status?: ExplorationStatusFilter | string | null;
  limit?: number;
  offset?: number;
}

export interface ExplorationListError {
  title: string;
  message: string;
  status: number | null;
  category: ApiError["category"] | "client_validation" | null;
}

export interface ExplorationStatusBadgeMeta {
  variant: BadgeVariant;
  label: string;
}

export interface ExplorationPaginationState {
  firstVisible: number;
  lastVisible: number;
  previousDisabled: boolean;
  nextDisabled: boolean;
  summaryText: string;
}

export function isValidUuid(value: string): boolean {
  return UUID_REGEX.test(value.trim());
}

export function parseExplorationStatusFilter(
  value: string | null | undefined,
): ExplorationStatusFilter {
  const normalized = value?.trim().toLowerCase() ?? "";
  switch (normalized) {
    case "completed":
    case "partial":
    case "failed":
      return normalized;
    default:
      return "all";
  }
}

export function buildListExplorationsQuery(
  input: BuildListExplorationsQueryInput = {},
): ListExplorationsQuery {
  const query: ListExplorationsQuery = {};

  if (input.projectId !== undefined && input.projectId !== null) {
    const trimmedProjectId = input.projectId.trim();
    if (trimmedProjectId !== "") {
      if (!isValidUuid(trimmedProjectId)) {
        throw new RangeError(
          "project_id filter must be a valid UUID.",
        );
      }
      query.project_id = trimmedProjectId;
    }
  }

  if (input.status !== undefined && input.status !== null) {
    const normalizedStatus = input.status.trim().toLowerCase();
    if (normalizedStatus !== "" && normalizedStatus !== "all") {
      query.status = normalizedStatus;
    }
  }

  const limit = input.limit ?? EXPLORATIONS_PAGE_SIZE;
  if (
    typeof limit !== "number" ||
    !Number.isInteger(limit) ||
    limit < MIN_EXPLORATIONS_PAGE_LIMIT ||
    limit > MAX_EXPLORATIONS_PAGE_LIMIT
  ) {
    throw new RangeError(
      `limit must be an integer between ${MIN_EXPLORATIONS_PAGE_LIMIT} and ${MAX_EXPLORATIONS_PAGE_LIMIT}.`,
    );
  }
  query.limit = limit;

  const offset = input.offset ?? 0;
  if (
    typeof offset !== "number" ||
    !Number.isInteger(offset) ||
    offset < 0
  ) {
    throw new RangeError("offset must be a non-negative integer.");
  }
  query.offset = offset;

  return query;
}

export function formatExplorationListError(error: unknown): ExplorationListError {
  if (isApiError(error)) {
    if (error.status === 503) {
      return {
        title: "Saved explorations unavailable",
        message:
          "PostgreSQL is not configured or the database is unavailable. Saved exploration browsing requires a working PostgreSQL connection.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Invalid exploration filter",
        message:
          "The exploration filter or pagination parameters are invalid. Review the query parameters and try again.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error") {
      return {
        title: "Exploration request timed out",
        message:
          "The backend database took too long to respond. Try again.",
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

    if (error.status !== null && error.status >= 500) {
      return {
        title: "Saved explorations unavailable",
        message:
          "The backend encountered a server error while retrieving saved explorations. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "Unable to load saved explorations",
      message:
        error.message ||
        "The backend rejected the saved explorations request.",
      status: error.status,
      category: error.category,
    };
  }

  if (error instanceof RangeError) {
    return {
      title: "Invalid exploration filter",
      message: error.message,
      status: null,
      category: "client_validation",
    };
  }

  return {
    title: "Saved explorations unavailable",
    message:
      "An unexpected error occurred while retrieving saved explorations.",
    status: null,
    category: null,
  };
}

export function formatExplorationDuration(
  durationSeconds: number | null | undefined,
): string {
  if (
    durationSeconds === null ||
    durationSeconds === undefined ||
    typeof durationSeconds !== "number" ||
    !Number.isFinite(durationSeconds) ||
    durationSeconds < 0
  ) {
    return "—";
  }

  if (durationSeconds === 0) {
    return "0s";
  }

  if (durationSeconds < 59.95) {
    return durationSeconds < 1
      ? `${durationSeconds.toFixed(2)}s`
      : `${durationSeconds.toFixed(1)}s`;
  }

  const roundedTotalSeconds = Math.round(durationSeconds);
  const minutes = Math.floor(roundedTotalSeconds / 60);
  const seconds = roundedTotalSeconds % 60;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

export function formatExplorationDate(
  value: string | null | undefined,
): string {
  if (typeof value !== "string" || value.trim() === "") {
    return "Date unavailable";
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Date unavailable";
  }

  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function formatUnknownStatusLabel(status: string): string {
  return status
    .replaceAll("_", " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

export function getExplorationStatusBadge(
  status: string | null | undefined,
): ExplorationStatusBadgeMeta {
  const normalized = status?.trim().toLowerCase() ?? "";
  switch (normalized) {
    case "completed":
      return { variant: "success", label: "Completed" };
    case "partial":
      return { variant: "warning", label: "Partial" };
    case "failed":
      return { variant: "danger", label: "Failed" };
    default:
      return {
        variant: "neutral",
        label: normalized ? formatUnknownStatusLabel(normalized) : "Unknown",
      };
  }
}

export function getExplorationPaginationState(
  data: Pick<
    PaginatedExplorationsResponse,
    "total" | "offset" | "items" | "has_more"
  > | null,
  requestedOffset: number,
  loading: boolean,
): ExplorationPaginationState {
  const effectiveOffset = data?.offset ?? requestedOffset;
  const previousDisabled = loading || effectiveOffset <= 0;
  const nextDisabled = loading || data === null || !data.has_more;

  if (!data) {
    return {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled,
      nextDisabled,
      summaryText: loading
        ? "Loading saved explorations..."
        : "Saved exploration pagination",
    };
  }

  const itemsCount = data.items.length;
  const firstVisible =
    data.total > 0 && itemsCount > 0
      ? Math.min(data.offset + 1, data.total)
      : 0;
  const lastVisible =
    data.total > 0 && itemsCount > 0
      ? Math.min(data.offset + itemsCount, data.total)
      : 0;

  let summaryText: string;
  if (loading) {
    summaryText = "Loading saved explorations...";
  } else if (data.total === 0) {
    summaryText = "0 saved explorations";
  } else if (itemsCount === 0) {
    summaryText = `Showing 0 of ${data.total} saved explorations`;
  } else {
    summaryText = `Showing ${firstVisible}–${lastVisible} of ${data.total} saved explorations`;
  }

  return {
    firstVisible,
    lastVisible,
    previousDisabled,
    nextDisabled,
    summaryText,
  };
}
