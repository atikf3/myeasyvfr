"use client";

import { useMemo, useState } from "react";
import ExportButtons from "@/components/ExportButtons";
import ResizeHandle from "@/components/ResizeHandle";
import SavedRoutesPanel from "@/components/SavedRoutesPanel";
import Sidebar from "@/components/Sidebar";
import TopBar from "@/components/TopBar";
import { VerdictBadge } from "@/components/flags";
import StepPanels from "@/components/panels/StepPanels";
import { useAccount } from "@/hooks/useAccount";
import { useActiveStep } from "@/hooks/useActiveStep";
import { useBriefing } from "@/hooks/useBriefing";
import { useContentWidth } from "@/hooks/useContentWidth";
import { useFlightWorkspace } from "@/hooks/useFlightWorkspace";
import { API_BASE } from "@/lib/api";
import { LocaleProvider, useT } from "@/lib/i18n";
import { NotamContext } from "@/lib/notam";
import { buildNavItems } from "@/lib/steps";
import type { WeightUnit } from "@/lib/units";

export default function Home() {
  return (
    <LocaleProvider>
      <HomeInner />
    </LocaleProvider>
  );
}

function HomeInner() {
  const { t } = useT();
  const [unit, setUnit] = useState<WeightUnit>("lb");
  const { contentWidth, contentRef, startDrag, resetWidth } = useContentWidth();
  const account = useAccount();
  const { briefing, briefedFlight, loading, refreshing, error, generate, isStale } = useBriefing();
  const ws = useFlightWorkspace({ generate, refreshSavedRoutes: account.refreshSavedRoutes });
  const { active, registerSection, scrollTo } = useActiveStep();

  const stale = isStale(ws.flight);
  const navItems = useMemo(() => buildNavItems(briefing, t), [briefing, t]);
  const contentStyle = contentWidth ? { width: contentWidth, maxWidth: "100%" } : undefined;

  return (
    <NotamContext.Provider value={ws.notamCtx}>
    <main className="mx-auto max-w-[1600px] px-4 sm:px-8">

      <TopBar
        unit={unit} onUnitChange={setUnit} loading={loading} refreshing={refreshing}
        onReset={ws.resetDefaults}
        onGenerate={() => generate(ws.flight)}
        onRefreshLive={() => generate(ws.flight, true)}
        user={account.user} isAdmin={account.isAdmin} onSignOut={account.signOut}
        navItems={navItems} active={active} onSelect={scrollTo}
      />

      {/* top spacing on large screens to replace the sticky bar padding */}
      <div className="hidden lg:block lg:h-6" />

      {error && (
        <div className="mb-5 rounded-xl border border-[var(--nogo)]/50 bg-[var(--nogo)]/10 px-4 py-3 text-[13px] text-[var(--nogo)]">
          {error}
          <span className="ml-2 text-[var(--muted)]">{t("backend_check", { url: API_BASE })}</span>
        </div>
      )}

      {/* ── desktop: fixed sidebar + resizable content ── */}
      <div className="flex items-start gap-5">

        {/* sidebar — fixed 220 px, sticky, desktop only */}
        <aside className="hidden w-[220px] shrink-0 lg:sticky lg:top-6 lg:flex lg:flex-col lg:gap-4 lg:self-start">
          {briefing && <VerdictBadge flag={briefing.overall} stale={stale} demo={briefing.demo_data} />}
          <Sidebar items={navItems} active={active} onSelect={scrollTo} />
          <ExportButtons flight={briefedFlight} enabled={!!briefing && !stale} layout="sidebar" />
          <SavedRoutesPanel
            user={account.user} flight={ws.flight} canSave={!stale} savedRoutes={account.savedRoutes}
            refreshSavedRoutes={account.refreshSavedRoutes}
            onLoadFlight={async (f) => { await ws.replaceFlight(f); await generate(f); }}
          />
        </aside>

        {/* content column — fills remaining space by default; user can drag right handle to set explicit width */}
        <div
          ref={contentRef}
          style={contentStyle}
          className={`min-w-0 space-y-0 ${contentWidth ? "shrink-0" : "flex-1"}`}
        >
          <StepPanels
            flight={ws.flight} patch={ws.patch} aircraft={ws.aircraft} minima={ws.minima}
            detail={ws.detail} unit={unit} briefing={briefing} loading={loading}
            onSelectProfile={ws.onSelectProfile} registerSection={registerSection}
          />
        </div>

        {/* drag handle — desktop only, right edge of content column */}
        <ResizeHandle onPointerDown={startDrag} onDoubleClick={resetWidth} />

      </div>

      {/* mobile export buttons */}
      <ExportButtons flight={briefedFlight} enabled={!!briefing && !stale} layout="mobile" />

    </main>
    </NotamContext.Provider>
  );
}
