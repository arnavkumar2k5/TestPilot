"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, type RefObject } from "react";

import {
  BrandMarkIcon,
  ChecklistIcon,
  CloseIcon,
  CompassIcon,
  FolderIcon,
  OverviewIcon,
  PlayActivityIcon,
} from "@/components/layout/Icons";
import {
  isNavItemActive,
  SIDEBAR_NAV_ITEMS,
  type NavIconKey,
} from "@/components/layout/navigation";

function renderNavIcon(icon: NavIconKey) {
  const cls = "h-4 w-4 shrink-0";
  switch (icon) {
    case "overview":
      return <OverviewIcon className={cls} aria-hidden="true" />;
    case "projects":
      return <FolderIcon className={cls} aria-hidden="true" />;
    case "explorations":
      return <CompassIcon className={cls} aria-hidden="true" />;
    case "testPlans":
      return <ChecklistIcon className={cls} aria-hidden="true" />;
    case "executions":
      return <PlayActivityIcon className={cls} aria-hidden="true" />;
  }
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const selector =
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter(
    (el) => !el.hasAttribute("disabled") && el.getAttribute("aria-hidden") !== "true",
  );
}

export interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  returnFocusRef?: RefObject<HTMLButtonElement | null>;
}

interface SidebarContentProps {
  pathname: string;
  onNavigate?: () => void;
  showCloseButton?: boolean;
  onClose?: () => void;
  closeButtonRef?: RefObject<HTMLButtonElement | null>;
}

function SidebarContent({
  pathname,
  onNavigate,
  showCloseButton = false,
  onClose,
  closeButtonRef,
}: SidebarContentProps) {
  return (
    <div className="flex h-full flex-col bg-slate-950 text-slate-200">
      <div className="flex h-14 items-center justify-between border-b border-slate-800/80 px-4">
        <Link
          href="/"
          onClick={onNavigate}
          className="flex items-center gap-2.5 rounded-md text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <BrandMarkIcon className="h-4 w-4" aria-hidden="true" />
          </span>
          <span className="flex flex-col leading-tight">
            <span className="text-sm font-semibold tracking-tight text-white">
              TestPilot AI
            </span>
            <span className="text-[11px] font-medium text-slate-400">
              Autonomous QA
            </span>
          </span>
        </Link>

        {showCloseButton && onClose ? (
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close navigation menu"
            className="inline-flex h-8 w-8 items-center justify-center rounded-md text-slate-300 transition-colors hover:bg-slate-800 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 lg:hidden"
          >
            <CloseIcon className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      <nav aria-label="Primary navigation" className="flex-1 space-y-1 px-3 py-4">
        <p className="px-2.5 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Workspace
        </p>
        <ul className="space-y-1">
          {SIDEBAR_NAV_ITEMS.map((item) => {
            const active = item.available && isNavItemActive(pathname, item.href);
            if (!item.available) {
              return (
                <li key={item.href}>
                  <span
                    aria-disabled="true"
                    title={`${item.label} workflow coming in a future step`}
                    className="flex cursor-not-allowed items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-sm font-medium text-slate-400/80"
                  >
                    <span className="flex items-center gap-2.5">
                      <span className="text-slate-400">
                        {renderNavIcon(item.icon)}
                      </span>
                      <span>{item.label}</span>
                    </span>
                    <span className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-slate-400">
                      Soon
                    </span>
                  </span>
                </li>
              );
            }

            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  onClick={onNavigate}
                  aria-current={active ? "page" : undefined}
                  className={`group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 ${
                    active
                      ? "bg-indigo-600/20 text-white ring-1 ring-inset ring-indigo-500/40"
                      : "text-slate-300 hover:bg-slate-900 hover:text-white"
                  }`}
                >
                  <span
                    className={
                      active
                        ? "text-indigo-400"
                        : "text-slate-400 group-hover:text-slate-200"
                    }
                  >
                    {renderNavIcon(item.icon)}
                  </span>
                  <span>{item.label}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="border-t border-slate-800/80 px-4 py-3 text-xs text-slate-400">
        <p className="font-medium text-slate-300">Read-only Exploration</p>
        <p className="mt-0.5 text-[11px] text-slate-400">
          Deterministic Playwright Verification
        </p>
      </div>
    </div>
  );
}

export function Sidebar({
  mobileOpen,
  onCloseMobile,
  returnFocusRef,
}: SidebarProps) {
  const pathname = usePathname() || "/";
  const drawerPanelRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasMobileOpenRef = useRef(false);
  const closedByDesktopResizeRef = useRef(false);

  // Move focus into the mobile drawer when opened, and restore focus to the
  // hamburger trigger button when closed on mobile.
  useEffect(() => {
    if (mobileOpen) {
      closedByDesktopResizeRef.current = false;
      wasMobileOpenRef.current = true;
      const target = closeButtonRef.current ?? drawerPanelRef.current;
      target?.focus();
    } else if (wasMobileOpenRef.current) {
      wasMobileOpenRef.current = false;
      if (!closedByDesktopResizeRef.current) {
        returnFocusRef?.current?.focus();
      }
      closedByDesktopResizeRef.current = false;
    }
  }, [mobileOpen, returnFocusRef]);

  // Trap Tab / Shift+Tab within the open drawer and close on Escape.
  useEffect(() => {
    if (!mobileOpen) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseMobile();
        return;
      }

      if (event.key !== "Tab") {
        return;
      }

      const panel = drawerPanelRef.current;
      if (!panel) {
        return;
      }

      const focusables = getFocusableElements(panel);
      if (focusables.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }

      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const activeElement = document.activeElement as HTMLElement | null;
      const insideDrawer = activeElement ? panel.contains(activeElement) : false;

      if (event.shiftKey) {
        if (!insideDrawer || activeElement === first) {
          event.preventDefault();
          last.focus();
        }
      } else if (!insideDrawer || activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [mobileOpen, onCloseMobile]);

  // Automatically close the mobile drawer when crossing to desktop breakpoint (>= lg: 1024px).
  useEffect(() => {
    if (!mobileOpen || typeof window.matchMedia !== "function") {
      return;
    }

    const mediaQuery = window.matchMedia("(min-width: 1024px)");
    const handleChange = (event: MediaQueryListEvent) => {
      if (event.matches) {
        closedByDesktopResizeRef.current = true;
        onCloseMobile();
      }
    };

    mediaQuery.addEventListener("change", handleChange);
    return () => {
      mediaQuery.removeEventListener("change", handleChange);
    };
  }, [mobileOpen, onCloseMobile]);

  return (
    <>
      <aside
        aria-label="Workspace sidebar"
        className="hidden w-64 shrink-0 border-r border-slate-800 lg:block"
      >
        <div className="sticky top-0 h-screen">
          <SidebarContent pathname={pathname} />
        </div>
      </aside>

      {mobileOpen ? (
        <div
          id="mobile-navigation-drawer"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
          className="fixed inset-0 z-50 flex lg:hidden"
        >
          <div
            className="fixed inset-0 bg-slate-950/60"
            aria-hidden="true"
            onClick={onCloseMobile}
          />
          <div
            ref={drawerPanelRef}
            tabIndex={-1}
            className="relative z-10 w-72 max-w-[85vw] border-r border-slate-800 shadow-xl focus:outline-none"
          >
            <SidebarContent
              pathname={pathname}
              onNavigate={onCloseMobile}
              showCloseButton
              onClose={onCloseMobile}
              closeButtonRef={closeButtonRef}
            />
          </div>
        </div>
      ) : null}
    </>
  );
}
