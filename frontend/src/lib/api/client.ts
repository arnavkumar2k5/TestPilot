import { API_TIMEOUT_MS, buildApiUrl, type ApiQueryParams } from "@/lib/api/config";
import { ApiError, parseApiErrorResponse } from "@/lib/api/errors";

export interface ApiRequestOptions {
  /** Timeout in milliseconds before aborting via AbortController. */
  timeoutMs?: number;
  /** Optional external AbortSignal for manual cancellation (e.g. component unmount). */
  signal?: AbortSignal;
  /** Additional request headers merged with JSON defaults. */
  headers?: HeadersInit;
  /** Fetch cache policy; defaults to `no-store` for live operational state. */
  cache?: RequestCache;
  /** Optional URL query parameters (undefined/null/empty values are omitted). */
  query?: ApiQueryParams;
}

function isAbortError(error: unknown): boolean {
  if (error instanceof DOMException && error.name === "AbortError") {
    return true;
  }
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    (error as { name?: unknown }).name === "AbortError"
  );
}

function makeTimeoutError(path: string, timeoutMs: number, cause?: unknown): ApiError {
  const timeoutSeconds = Math.max(1, Math.round(timeoutMs / 1000));
  return new ApiError({
    message: `Request to ${path} timed out after ${timeoutSeconds}s. The backend operation may still be running or unreachable.`,
    status: null,
    category: "timeout_error",
    endpoint: path,
    cause,
  });
}

function makeAbortedError(path: string, cause?: unknown): ApiError {
  return new ApiError({
    message: `Request to ${path} was cancelled.`,
    status: null,
    category: "aborted",
    endpoint: path,
    cause,
  });
}

function readResponseTextWithAbort(
  response: Response,
  signal: AbortSignal,
): Promise<string> {
  if (signal.aborted) {
    return Promise.reject(
      signal.reason instanceof Error
        ? signal.reason
        : new DOMException("The operation was aborted.", "AbortError"),
    );
  }

  const textPromise = response.text();
  return new Promise<string>((resolve, reject) => {
    let settled = false;

    const onAbort = (): void => {
      if (settled) {
        return;
      }
      settled = true;
      reject(
        signal.reason instanceof Error
          ? signal.reason
          : new DOMException("The operation was aborted.", "AbortError"),
      );
    };

    signal.addEventListener("abort", onAbort, { once: true });

    textPromise.then(
      (text) => {
        signal.removeEventListener("abort", onAbort);
        if (!settled) {
          settled = true;
          resolve(text);
        }
      },
      (err: unknown) => {
        signal.removeEventListener("abort", onAbort);
        if (!settled) {
          settled = true;
          reject(err);
        }
      },
    );
  });
}

async function executeJsonRequest<TResponse>(
  method: "GET" | "POST",
  path: string,
  body?: unknown,
  options: ApiRequestOptions = {},
): Promise<TResponse> {
  const timeoutMs = options.timeoutMs ?? API_TIMEOUT_MS.READ;
  const url = buildApiUrl(path, options.query);

  if (options.signal?.aborted) {
    throw new ApiError({
      message: `Request to ${path} was cancelled before sending.`,
      status: null,
      category: "aborted",
      endpoint: path,
    });
  }

  const controller = new AbortController();
  let timedOut = false;
  let cancelled = false;
  let timerId: ReturnType<typeof setTimeout> | undefined;

  const clearAbortTimer = (): void => {
    if (timerId !== undefined) {
      clearTimeout(timerId);
      timerId = undefined;
    }
  };

  const onExternalAbort = (): void => {
    if (timedOut || controller.signal.aborted) {
      return;
    }
    cancelled = true;
    clearAbortTimer();
    controller.abort(options.signal?.reason);
  };

  if (options.signal) {
    options.signal.addEventListener("abort", onExternalAbort, { once: true });
  }

  if (timeoutMs > 0) {
    timerId = setTimeout(() => {
      if (cancelled || controller.signal.aborted) {
        return;
      }
      timedOut = true;
      controller.abort();
    }, timeoutMs);
  }

  const headers = new Headers(options.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  let serializedBody: string | undefined;
  if (body !== undefined) {
    if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    serializedBody = JSON.stringify(body);
  }

  // Single outer try/finally keeps both timeout timer and external AbortSignal active
  // through fetch, header receipt, response body consumption, and JSON parsing.
  try {
    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers,
        body: serializedBody,
        signal: controller.signal,
        cache: options.cache ?? "no-store",
      });
    } catch (err: unknown) {
      if (timedOut) {
        throw makeTimeoutError(path, timeoutMs, err);
      }
      if (cancelled || options.signal?.aborted || isAbortError(err)) {
        throw makeAbortedError(path, err);
      }
      throw new ApiError({
        message: `Network error calling ${url}. Ensure the TestPilot backend server is running and reachable.`,
        status: null,
        category: "network_error",
        endpoint: path,
        cause: err,
      });
    }

    let rawBody = "";
    try {
      rawBody = await readResponseTextWithAbort(response, controller.signal);
    } catch (err: unknown) {
      if (timedOut) {
        throw makeTimeoutError(path, timeoutMs, err);
      }
      if (cancelled || options.signal?.aborted || isAbortError(err)) {
        throw makeAbortedError(path, err);
      }
      throw new ApiError({
        message: `Failed reading response body from ${path} (HTTP ${response.status}).`,
        status: response.status,
        category: "network_error",
        endpoint: path,
        cause: err,
      });
    }

    if (timedOut) {
      throw makeTimeoutError(path, timeoutMs);
    }
    if (cancelled || options.signal?.aborted) {
      throw makeAbortedError(path);
    }

    if (!response.ok) {
      throw parseApiErrorResponse(response.status, response.statusText, rawBody, path);
    }

    if (!rawBody.trim()) {
      throw new ApiError({
        message: `Backend returned an empty JSON response for ${path} (HTTP ${response.status}).`,
        status: response.status,
        category: "parse_error",
        endpoint: path,
      });
    }

    try {
      return JSON.parse(rawBody) as TResponse;
    } catch (err: unknown) {
      if (timedOut) {
        throw makeTimeoutError(path, timeoutMs, err);
      }
      if (cancelled || options.signal?.aborted) {
        throw makeAbortedError(path, err);
      }
      throw new ApiError({
        message: `Backend returned invalid JSON for ${path} (HTTP ${response.status}).`,
        status: response.status,
        category: "parse_error",
        endpoint: path,
        rawDetail: rawBody.slice(0, 300),
        cause: err,
      });
    }
  } finally {
    clearAbortTimer();
    if (options.signal) {
      options.signal.removeEventListener("abort", onExternalAbort);
    }
  }
}

export function apiGet<TResponse>(
  path: string,
  options?: ApiRequestOptions,
): Promise<TResponse> {
  return executeJsonRequest<TResponse>("GET", path, undefined, options);
}

export function apiPost<TResponse, TBody = unknown>(
  path: string,
  body: TBody,
  options?: ApiRequestOptions,
): Promise<TResponse> {
  return executeJsonRequest<TResponse>("POST", path, body, options);
}
