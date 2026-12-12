export type NavIconKey = "overview" | "projects" | "testPlans" | "executions";

export interface NavItem {
  label: string;
  href: "/" | "/projects" | "/test-plans" | "/executions";
  icon: NavIconKey;
  available: boolean;
}

export const SIDEBAR_NAV_ITEMS: readonly NavItem[] = [
  { label: "Overview", href: "/", icon: "overview", available: true },
  { label: "Projects", href: "/projects", icon: "projects", available: false },
  { label: "Test Plans", href: "/test-plans", icon: "testPlans", available: false },
  { label: "Executions", href: "/executions", icon: "executions", available: false },
] as const;

export function isNavItemActive(pathname: string, href: NavItem["href"]): boolean {
  if (href === "/") {
    return pathname === "/";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}
