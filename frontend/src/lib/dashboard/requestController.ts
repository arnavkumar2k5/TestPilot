import { getDashboardSummary } from "@/lib/api/dashboard";
import type { DashboardSummaryResponse } from "@/lib/types/testpilot";

export interface DashboardRequestCallbacks {
  onStart: () => void;
  onSuccess: (summary: DashboardSummaryResponse) => void;
  onError: (error: unknown) => void;
}

export type DashboardSummaryFetcher = (options: {
  signal: AbortSignal;
}) => Promise<DashboardSummaryResponse>;

export interface DashboardSummaryRequestController {
  load: (callbacks: DashboardRequestCallbacks) => Promise<void>;
  dispose: () => void;
}

export function createDashboardSummaryRequestController(
  fetchSummary: DashboardSummaryFetcher = getDashboardSummary,
): DashboardSummaryRequestController {
  let requestId = 0;
  let disposed = false;
  let activeController: AbortController | null = null;

  return {
    async load(callbacks) {
      if (disposed) {
        return;
      }

      activeController?.abort();
      const controller = new AbortController();
      const currentRequestId = requestId + 1;
      requestId = currentRequestId;
      activeController = controller;
      callbacks.onStart();

      let summary: DashboardSummaryResponse;
      try {
        summary = await fetchSummary({ signal: controller.signal });
      } catch (error: unknown) {
        if (
          !disposed &&
          requestId === currentRequestId &&
          !controller.signal.aborted
        ) {
          callbacks.onError(error);
        }
        return;
      } finally {
        if (requestId === currentRequestId) {
          activeController = null;
        }
      }

      if (!disposed && requestId === currentRequestId) {
        callbacks.onSuccess(summary);
      }
    },
    dispose() {
      disposed = true;
      requestId += 1;
      activeController?.abort();
      activeController = null;
    },
  };
}
