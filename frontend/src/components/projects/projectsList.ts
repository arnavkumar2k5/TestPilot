import { isApiError, type ApiError } from "@/lib/api/errors";
import type {
  PaginatedProjectsResponse,
  PaginationQuery,
  ProjectSummary,
} from "@/lib/types/testpilot";

export const PROJECTS_PAGE_SIZE = 20;
export const MIN_PROJECTS_PAGE_LIMIT = 1;
export const MAX_PROJECTS_PAGE_LIMIT = 100;

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface BuildListProjectsQueryInput {
  limit?: number;
  offset?: number;
}

export interface ProjectListError {
  title: string;
  message: string;
  status: number | null;
  category: ApiError["category"] | "client_validation" | null;
}

export interface ProjectPaginationState {
  firstVisible: number;
  lastVisible: number;
  previousDisabled: boolean;
  nextDisabled: boolean;
  summaryText: string;
}

export function isValidProjectId(value: string): boolean {
  return UUID_REGEX.test(value.trim());
}

export function buildListProjectsQuery(
  input: BuildListProjectsQueryInput = {},
): PaginationQuery {
  const limit = input.limit ?? PROJECTS_PAGE_SIZE;
  if (
    typeof limit !== "number" ||
    !Number.isInteger(limit) ||
    limit < MIN_PROJECTS_PAGE_LIMIT ||
    limit > MAX_PROJECTS_PAGE_LIMIT
  ) {
    throw new RangeError(
      `limit must be an integer between ${MIN_PROJECTS_PAGE_LIMIT} and ${MAX_PROJECTS_PAGE_LIMIT}.`,
    );
  }

  const offset = input.offset ?? 0;
  if (
    typeof offset !== "number" ||
    !Number.isInteger(offset) ||
    offset < 0
  ) {
    throw new RangeError("offset must be a non-negative integer.");
  }

  return { limit, offset };
}

export function formatProjectListError(error: unknown): ProjectListError {
  if (isApiError(error)) {
    if (error.status === 503) {
      return {
        title: "Saved projects unavailable",
        message:
          "PostgreSQL is not configured or the database is unavailable. Project browsing requires a working PostgreSQL connection.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Invalid project request",
        message:
          "The project pagination or filter parameters are invalid. Review the request and try again.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error") {
      return {
        title: "Projects request timed out",
        message: "The backend database took too long to respond. Try again.",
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
        title: "Saved projects unavailable",
        message:
          "The backend returned an unexpected response while retrieving projects. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status !== null && error.status >= 500) {
      return {
        title: "Saved projects unavailable",
        message:
          "The backend encountered a server error while retrieving saved projects. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "Unable to load projects",
      message: "The saved projects request could not be completed. Try again.",
      status: error.status,
      category: error.category,
    };
  }

  if (error instanceof RangeError) {
    return {
      title: "Invalid project request",
      message: error.message,
      status: null,
      category: "client_validation",
    };
  }

  return {
    title: "Saved projects unavailable",
    message: "An unexpected error occurred while retrieving saved projects.",
    status: null,
    category: null,
  };
}

export function formatProjectDate(value: string | null | undefined): string {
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

export function formatProjectOrigin(
  project: Partial<
    Pick<ProjectSummary, "normalized_origin" | "base_url" | "hostname">
  > | null | undefined,
): string {
  if (!project) {
    return "Origin unavailable";
  }

  const candidates = [
    project.normalized_origin,
    project.base_url,
    project.hostname,
  ];
  for (const candidate of candidates) {
    if (typeof candidate === "string") {
      const trimmed = candidate.trim();
      if (trimmed !== "") {
        return trimmed;
      }
    }
  }

  return "Origin unavailable";
}

export function formatProjectName(
  name: string | null | undefined,
  hostname?: string | null,
): string {
  const trimmedName = typeof name === "string" ? name.trim() : "";
  if (trimmedName !== "") {
    return trimmedName;
  }

  const trimmedHost = typeof hostname === "string" ? hostname.trim() : "";
  if (trimmedHost !== "") {
    return trimmedHost;
  }

  return "Unnamed project";
}

export function formatEntityCount(
  count: number | null | undefined,
  singular: string,
  plural = `${singular}s`,
): string {
  const safeCount =
    typeof count === "number" && Number.isFinite(count) && count >= 0
      ? Math.trunc(count)
      : 0;
  return `${safeCount} ${safeCount === 1 ? singular : plural}`;
}

export function getProjectPaginationState(
  data: Pick<
    PaginatedProjectsResponse,
    "total" | "offset" | "items" | "has_more"
  > | null,
  requestedOffset: number,
  loading: boolean,
): ProjectPaginationState {
  const effectiveOffset = data?.offset ?? requestedOffset;
  const previousDisabled = loading || effectiveOffset <= 0;
  const nextDisabled = loading || data === null || !data.has_more;

  if (!data) {
    return {
      firstVisible: 0,
      lastVisible: 0,
      previousDisabled,
      nextDisabled,
      summaryText: loading ? "Loading projects..." : "Project pagination",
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
    summaryText = "Loading projects...";
  } else if (data.total === 0) {
    summaryText = "0 saved projects";
  } else if (itemsCount === 0) {
    summaryText = `Showing 0 of ${data.total} saved projects`;
  } else {
    summaryText = `Showing ${firstVisible}–${lastVisible} of ${data.total} saved projects`;
  }

  return {
    firstVisible,
    lastVisible,
    previousDisabled,
    nextDisabled,
    summaryText,
  };
}
