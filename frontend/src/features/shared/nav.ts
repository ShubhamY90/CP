import type { UserRole } from "../../api/auth";

/** Each role's home page. */
export function homeFor(role?: UserRole | null): string {
  switch (role) {
    case "farmer": return "/farmer";
    case "insurer": return "/insurer";
    case "auditor": return "/auditor";
    case "admin": return "/admin";
    default: return "/";
  }
}

export interface NavItem { to: string; label: string; end?: boolean; more?: boolean; hero?: boolean }

/** The menu each role sees in the top bar: four main items, the rest under "More". */
export function navFor(role?: UserRole | null): NavItem[] {
  switch (role) {
    case "farmer":
      return [
        { to: "/farmer", label: "Dashboard", end: true },
        { to: "/farmer/farms", label: "My Farms" },
        { to: "/farmer/claims", label: "Claims" },
        { to: "/farmer/profile", label: "Profile" },
      ];
    case "insurer":
    case "admin":
      return [
        { to: "/insurer", label: "Dashboard", end: true },
        { to: "/insurer/assistant", label: "Ask ClaimPilot", hero: true },
        { to: "/insurer/claims", label: "Claims" },
        { to: "/insurer/farmers", label: "Farmers" },
        { to: "/insurer/command", label: "Command Centre", more: true },
        { to: "/insurer/replay", label: "Replay", more: true },
        { to: "/insurer/basis-risk", label: "Basis Risk", more: true },
        { to: "/insurer/map", label: "Operations Map", more: true },
        { to: "/auditor/audit", label: "Audit log", more: true },
        ...(role === "admin" ? [{ to: "/admin", label: "Admin", more: true }] : []),
      ];
    case "auditor":
      return [
        { to: "/auditor", label: "Dashboard", end: true },
        { to: "/insurer/claims", label: "Claims" },
        { to: "/insurer/farmers", label: "Farmers" },
        { to: "/auditor/audit", label: "Audit log" },
        { to: "/insurer/command", label: "Command Centre", more: true },
        { to: "/insurer/basis-risk", label: "Basis Risk", more: true },
        { to: "/insurer/replay", label: "Replay", more: true },
        { to: "/insurer/map", label: "Operations Map", more: true },
      ];
    default:
      return [];
  }
}

export interface TabGroup { match: string[]; tabs: { to: string; label: string; i18n?: string }[] }

/** Pages merged under one menu item show tabs to switch between them. */
export const TAB_GROUPS: TabGroup[] = [
  { match: ["/insurer/farmers", "/insurer/policies"], tabs: [
    { to: "/insurer/farmers", label: "Farmers" }, { to: "/insurer/policies", label: "Policies" }] },
  { match: ["/farmer/farms", "/farmer/map", "/farmer/policy"], tabs: [
    { to: "/farmer/farms", label: "My Farms", i18n: "nav.farms" }, { to: "/farmer/map", label: "Farm Map", i18n: "nav.map" },
    { to: "/farmer/policy", label: "My Policy", i18n: "nav.policy" }] },
  { match: ["/farmer/profile", "/farmer/bank"], tabs: [
    { to: "/farmer/profile", label: "Profile", i18n: "nav.profile" }, { to: "/farmer/bank", label: "Bank", i18n: "nav.bank" }] },
];

/** The tab group for a path, or null. Forms ("/new", "/edit") and detail pages get no tabs. */
export function tabsFor(path: string): TabGroup | null {
  const clean = path.split("?")[0].replace(/\/$/, "");
  return TAB_GROUPS.find((g) => g.match.includes(clean)) ?? null;
}

/** The main menu item a merged page belongs to, so the top bar stays highlighted on its tabs. */
export function menuOwner(path: string): string | null {
  const g = tabsFor(path);
  return g ? g.tabs[0].to : null;
}

const PREFIXES: Record<UserRole, string[]> = {
  farmer: ["/farmer"],
  insurer: ["/insurer", "/auditor/audit"],
  admin: ["/insurer", "/admin", "/auditor"],
  auditor: ["/auditor", "/insurer/farmers", "/insurer/policies", "/insurer/map", "/insurer/claims", "/insurer/command", "/insurer/basis-risk", "/insurer/replay"],
};

/** True if this role may open the path, so a post-login redirect never lands on "Access Denied". */
export function canVisit(role: UserRole, path: string): boolean {
  const clean = path.split("?")[0];
  if (role === "auditor" && (clean.endsWith("/new") || clean.endsWith("/edit"))) return false;
  return PREFIXES[role].some((p) => clean === p || clean.startsWith(p + "/"));
}
