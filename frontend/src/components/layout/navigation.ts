export type NavIconKey =
  | "overview"
  | "projects"
  | "explorations"
  | "testPlans"
  | "executions";

export interface NavItem {
  label: string;
  href: "/" | "/projects" | "/explorations" | "/test-plans" | "/executions";
  icon: NavIconKey;
  available: boolean;
}

export const SIDEBAR_NAV_ITEMS: readonly NavItem[] = [
  { label: "Overview", href: "/", icon: "overview", available: true },
  { label: "Projects", href: "/projects", icon: "projects", available: false },
  { label: "Explorations", href: "/explorations", icon: "explorations", available: true },
  { label: "Test Plans", href: "/test-plans", icon: "testPlans", available: true },
  { label: "Executions", href: "/executions", icon: "executions", available: true },
] as const;

export function isNavItemActive(pathname: string, href: NavItem["href"]): boolean {
  if (href === "/") {
    return pathname === "/";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}
