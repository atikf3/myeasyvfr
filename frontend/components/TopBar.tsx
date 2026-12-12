"use client";

import Sidebar, { type NavItem } from "@/components/Sidebar";
import ThemeToggle from "@/components/ThemeToggle";
import LanguageSwitcher from "@/components/LanguageSwitcher";
import type { AuthUser } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import type { WeightUnit } from "@/lib/units";

interface Props {
  unit: WeightUnit;
  onUnitChange: (u: WeightUnit) => void;
  loading: boolean;
  refreshing: boolean;
  onReset: () => void;
  onGenerate: () => void;
  onRefreshLive: () => void;
  user: AuthUser | null;
  isAdmin: boolean;
  onSignOut: () => void;
  navItems: NavItem[];
  active: string;
  onSelect: (id: string) => void;
}

/** Sticky top bar (small screens) / static header (large screens), with the mobile nav strip. */
export default function TopBar({
  unit, onUnitChange, loading, refreshing, onReset, onGenerate, onRefreshLive,
  user, isAdmin, onSignOut, navItems, active, onSelect,
}: Readonly<Props>) {
  const { t } = useT();
  return (
    <div className="sticky top-0 z-40 -mx-4 bg-[var(--bg)] px-4 pb-2 pt-5 shadow-[0_1px_0_var(--line)] sm:-mx-8 sm:px-8 lg:static lg:mx-0 lg:bg-transparent lg:px-0 lg:pt-6 lg:shadow-none">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-black tracking-tight">
            my<span className="text-[var(--accent)]">Easy</span>VFR
          </h1>
          <p className="mt-0.5 text-[12px] text-[var(--muted)]">
            {t("tagline")}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <LanguageSwitcher />
          <ThemeToggle />
          <div className="flex overflow-hidden rounded-lg border border-[var(--line)]">
            {(["lb", "kg"] as WeightUnit[]).map((u) => (
              <button
                key={u}
                onClick={() => onUnitChange(u)}
                className={`px-3 py-2 text-[12px] font-bold uppercase transition ${
                  unit === u
                    ? "bg-[var(--accent)] text-white"
                    : "bg-[var(--panel)] text-[var(--muted)] hover:text-[var(--ink)]"
                }`}
              >
                {u}
              </button>
            ))}
          </div>
          <button
            onClick={onReset}
            className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)]"
            title="Reset all fields to example flight defaults"
          >
            {t("reset_defaults")}
          </button>
          <button
            onClick={onGenerate}
            disabled={loading}
            className="rounded-lg bg-[var(--accent)] px-4 py-2 text-[13px] font-bold text-white shadow-lg shadow-[var(--accent)]/20 transition hover:brightness-110 disabled:opacity-50"
          >
            {loading && !refreshing ? t("generating") : t("generate")}
          </button>
          <button
            onClick={onRefreshLive}
            disabled={loading}
            title={t("refresh_live_title")}
            className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)] disabled:opacity-50"
          >
            <span aria-hidden className={refreshing ? "inline-block animate-spin" : "inline-block"}>↻</span>{" "}
            {refreshing ? t("refreshing") : t("refresh_live")}
          </button>
          {user ? (
            <div className="flex items-center gap-2">
              <span className="hidden text-[11px] text-[var(--muted)] sm:block" title={user.email}>
                {user.email.split("@")[0]}
              </span>
              {isAdmin && (
                <a
                  href="/admin"
                  className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)]"
                >
                  {t("admin_menu_link")}
                </a>
              )}
              <button
                onClick={onSignOut}
                className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:text-[var(--ink)]"
                title={t("sign_out")}
              >
                {t("sign_out")}
              </button>
            </div>
          ) : (
            <a
              href="/login"
              className="rounded-lg border border-[var(--line)] bg-[var(--panel)] px-3 py-2 text-[12px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:text-[var(--ink)]"
            >
              {t("sign_in")}
            </a>
          )}
        </div>
      </header>

      {/* mobile nav strip (horizontal scroll) — inside sticky bar */}
      <div className="mt-3 lg:hidden">
        <Sidebar items={navItems} active={active} onSelect={onSelect} />
      </div>
    </div>
  );
}
