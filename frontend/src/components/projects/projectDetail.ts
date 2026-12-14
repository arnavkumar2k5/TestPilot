import { isValidProjectId } from "@/components/projects/projectsList";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { PaginatedResponse } from "@/lib/types/testpilot";

export const PROJECT_SECTION_PAGE_SIZE = 5;
export const MIN_PROJECT_SECTION_LIMIT = 1;
export const MAX_PROJECT_SECTION_LIMIT = 100;

export type ProjectSectionKind = "explorations" | "test_plans" | "executions";

export interface ProjectDetailError {
  title: string;
  message: string;
  status: number | null;
  category: ApiError["category"] | "client_validation" | null;
}

export interface ProjectSectionPaginationQuery {
  projectId: string;
  limit: number;
  offset: number;
}

export interface ProjectSectionPaginationState {
  firstVisible: number;
  lastVisible: number;
  previousDisabled: boolean;
  nextDisabled: boolean;
  summaryText: string;
}

const SECTION_LABELS: Record<
  ProjectSectionKind,
  { singular: string; plural: string; route: string }
> = {
  explorations: {
    singular: "exploration",
    plural: "explorations",
    route: "/explorations",
  },
  test_plans: {
    singular: "test plan",
    plural: "test plans",
    route: "/test-plans",
  },
  executions: {
    singular: "execution",
    plural: "executions",
    route: "/executions",
  },
};

export function formatProjectDetailError(error: unknown): ProjectDetailError {
  if (isApiError(error)) {
    if (error.status === 404) {
      return {
        title: "Project not found",
        message: "No saved project matches this project ID.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: "Invalid project ID",
        message: "The project ID must be a valid UUID.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 503) {
      return {
        title: "Saved projects unavailable",
        message:
          "PostgreSQL is not configured or the database is unavailable. Project details require a working PostgreSQL connection.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error") {
      return {
        title: "Project request timed out",
        message: "The backend took too long to load this project. Try again.",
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
        title: "Project unavailable",
        message:
          "The backend returned an unexpected response while loading this project. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    if (error.status !== null && error.status >= 500) {
      return {
        title: "Project unavailable",
        message:
          "The backend encountered a server error while loading this project. Try again later.",
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: "Project unavailable",
      message: "The project detail request could not be completed. Try again.",
      status: error.status,
      category: error.category,
    };
  }

  if (error instanceof RangeError) {
    return {
      title: "Invalid project ID",
      message: "The project ID must be a valid UUID.",
      status: null,
      category: "client_validation",
    };
  }

  return {
    title: "Project unavailable",
    message: "An unexpected error occurred while retrieving this project.",
    status: null,
    category: null,
  };
}

export function formatProjectSectionError(
  section: ProjectSectionKind,
  error: unknown,
): ProjectDetailError {
  const { plural } = SECTION_LABELS[section];

  if (isApiError(error)) {
    if (error.status === 404) {
      return {
        title: `Project ${plural} unavailable`,
        message: `The parent project could not be found while loading ${plural}.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 422 || error.category === "validation_error") {
      return {
        title: `Invalid ${plural} filter`,
        message: `The project ID or pagination parameters for ${plural} are invalid.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.status === 503) {
      return {
        title: `Project ${plural} unavailable`,
        message: `PostgreSQL is not configured or unavailable, so ${plural} could not be loaded.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "timeout_error") {
      return {
        title: `Project ${plural} timed out`,
        message: `Loading ${plural} for this project timed out. Try again.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "network_error") {
      return {
        title: "Backend unavailable",
        message: `Could not reach the backend while loading ${plural}. Check your connection and try again.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.category === "parse_error") {
      return {
        title: `Project ${plural} unavailable`,
        message: `The backend returned an unexpected response while loading ${plural}.`,
        status: error.status,
        category: error.category,
      };
    }

    if (error.status !== null && error.status >= 500) {
      return {
        title: `Project ${plural} unavailable`,
        message: `The backend encountered a server error while loading ${plural}. Try again later.`,
        status: error.status,
        category: error.category,
      };
    }

    return {
      title: `Project ${plural} unavailable`,
      message: `Could not load ${plural} for this project. Try again.`,
      status: error.status,
      category: error.category,
    };
  }

  if (error instanceof RangeError) {
    return {
      title: `Invalid ${plural} filter`,
      message: `The project ID or pagination values for ${plural} are invalid.`,
      status: null,
      category: "client_validation",
    };
  }

  return {
    title: `Project ${plural} unavailable`,
    message: `An unexpected error occurred while loading ${plural}.`,
    status: null,
    category: null,
  };
}

export function buildProjectSectionPaginationQuery(
  projectId: string,
  offset = 0,
  limit = PROJECT_SECTION_PAGE_SIZE,
): ProjectSectionPaginationQuery {
  const trimmedProjectId = projectId.trim();
  if (!isValidProjectId(trimmedProjectId)) {
    throw new RangeError("project_id must be a valid UUID.");
  }

  if (
    typeof limit !== "number" ||
    !Number.isInteger(limit) ||
    limit < MIN_PROJECT_SECTION_LIMIT ||
    limit > MAX_PROJECT_SECTION_LIMIT
  ) {
    throw new RangeError(
      `limit must be an integer between ${MIN_PROJECT_SECTION_LIMIT} and ${MAX_PROJECT_SECTION_LIMIT}.`,
    );
  }

  if (typeof offset !== "number" || !Number.isInteger(offset) || offset < 0) {
    throw new RangeError("offset must be a non-negative integer.");
  }

  return {
    projectId: trimmedProjectId,
    limit,
    offset,
  };
}

export function buildFilteredListHref(
  section: ProjectSectionKind,
  projectId: string,
): string {
  const trimmedProjectId = projectId.trim();
  if (!isValidProjectId(trimmedProjectId)) {
    throw new RangeError("project_id must be a valid UUID.");
  }
  const { route } = SECTION_LABELS[section];
  return `${route}?project_id=${encodeURIComponent(trimmedProjectId)}`;
}

export function getProjectSectionPaginationState<T>(
  data: Pick<
    PaginatedResponse<T>,
    "total" | "offset" | "items" | "has_more"
  > | null,
  requestedOffset: number,
  loading: boolean,
  section: ProjectSectionKind,
): ProjectSectionPaginationState {
  const { plural } = SECTION_LABELS[section];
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
        ? `Loading ${plural}...`
        : `Project ${plural} pagination`,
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
    summaryText = `Loading ${plural}...`;
  } else if (data.total === 0) {
    summaryText = `0 ${plural}`;
  } else if (itemsCount === 0) {
    summaryText = `Showing 0 of ${data.total} ${plural}`;
  } else {
    summaryText = `Showing ${firstVisible}–${lastVisible} of ${data.total} ${plural}`;
  }

  return {
    firstVisible,
    lastVisible,
    previousDisabled,
    nextDisabled,
    summaryText,
  };
}
