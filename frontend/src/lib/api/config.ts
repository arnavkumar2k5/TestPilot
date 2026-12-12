export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export const API_TIMEOUT_MS = {
  /** Health checks and database read endpoints (10 seconds). */
  READ: 10_000,
  /** Gemini test plan generation and LLM-assisted regeneration (90 seconds). */
  GENERATION: 90_000,
  /** TinyFish exploration, DOM inspection, and Playwright execution (300 seconds). */
  LONG_RUNNING: 300_000,
} as const;

export type ApiQueryValue = string | number | boolean | null | undefined;
export type ApiQueryParams = Record<string, ApiQueryValue>;

export function getApiBaseUrl(): string {
  const raw = process.env.NEXT_PUBLIC_API_BASE_URL?.trim() ?? "";
  const cleaned = raw.replace(/\/+$/, "");
  return cleaned || DEFAULT_API_BASE_URL;
}

export function buildApiUrl(path: string, query?: ApiQueryParams): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${getApiBaseUrl()}${normalizedPath}`;
  if (!query) {
    return url;
  }

  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null) {
      continue;
    }
    const asString = String(value).trim();
    if (asString === "") {
      continue;
    }
    search.set(key, asString);
  }

  const qs = search.toString();
  return qs ? `${url}?${qs}` : url;
}
