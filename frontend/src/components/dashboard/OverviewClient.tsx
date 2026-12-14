"use client";

import { useCallback, useRef } from "react";

import { OverviewDashboard } from "@/components/dashboard/OverviewDashboard";
import { ExplorationWorkflow } from "@/components/exploration";

export function OverviewClient() {
  const refreshDashboardRef = useRef<() => void>(() => {});
  const handleRefreshReady = useCallback((refresh: () => void) => {
    refreshDashboardRef.current = refresh;
  }, []);
  const refreshDashboard = useCallback(() => {
    refreshDashboardRef.current();
  }, []);

  return (
    <>
      <ExplorationWorkflow onDashboardRefresh={refreshDashboard} />
      <OverviewDashboard onRefreshReady={handleRefreshReady} />
    </>
  );
}
