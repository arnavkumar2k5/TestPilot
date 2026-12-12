"use client";

import { usePathname } from "next/navigation";
import type { RefObject } from "react";

import { BackendHealthIndicator } from "@/components/layout/BackendHealthIndicator";
import { MenuIcon } from "@/components/layout/Icons";
import { isNavItemActive, SIDEBAR_NAV_ITEMS } from "@/components/layout/navigation";

export interface TopbarProps {
  mobileOpen: boolean;
  onOpenMobileMenu: () => void;
  menuButtonRef?: RefObject<HTMLButtonElement | null>;
}

function getSectionTitle(pathname: string): string {
  const matched = SIDEBAR_NAV_ITEMS.find(
    (item) => item.available && isNavItemActive(pathname, item.href),
  );
  return matched ? matched.label : "Workspace";
}

export function Topbar({
  mobileOpen,
  onOpenMobileMenu,
  menuButtonRef,
}: TopbarProps) {
  const pathname = usePathname() || "/";
  const sectionTitle = getSectionTitle(pathname);

  return (
    <header className="sticky top-0 z-30 flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-slate-200 bg-white/95 px-4 py-2 backdrop-blur-xs sm:px-6 lg:px-8">
      <div className="flex min-w-0 items-center gap-3">
        <button
          ref={menuButtonRef}
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          aria-expanded={mobileOpen}
          aria-controls="mobile-navigation-drawer"
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 transition-colors hover:bg-slate-50 hover:text-slate-900 lg:hidden"
        >
          <MenuIcon className="h-4 w-4" aria-hidden="true" />
        </button>

        <div className="flex min-w-0 items-center gap-2 text-sm">
          <span className="hidden font-medium text-slate-400 sm:inline">
            TestPilot AI
          </span>
          <span className="hidden text-slate-300 sm:inline" aria-hidden="true">
            /
          </span>
          <span className="truncate font-semibold text-slate-800">{sectionTitle}</span>
        </div>
      </div>

      <BackendHealthIndicator />
    </header>
  );
}
