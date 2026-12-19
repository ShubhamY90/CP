import { NavLink, useLocation } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import { useI18n } from "../../i18n";
import { tabsFor } from "./nav";

/** Tabs for pages merged under one menu item (Farmers + Policies, My Farms + map + policy, Profile + bank). */
export default function SectionTabs() {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const { t } = useI18n();
  const group = user ? tabsFor(pathname) : null;
  if (!group) return null;
  return (
    <div className="max-w-6xl mx-auto px-6 pt-4" data-tour="section-tabs">
      <div role="tablist" className="inline-flex gap-1 rounded-full bg-sunken/70 border border-line/70 p-1">
        {group.tabs.map((tab) => (
          <NavLink key={tab.to} to={tab.to} role="tab"
            className={({ isActive }) => `px-4 py-1.5 rounded-full text-[13px] font-semibold transition ${isActive ? "bg-surface text-ink shadow-sm" : "text-ink-soft hover:text-ink"}`}>
            {tab.i18n ? t(tab.i18n) : tab.label}
          </NavLink>
        ))}
      </div>
    </div>
  );
}
