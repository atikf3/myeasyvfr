"use client";

import BriefingView from "@/components/BriefingView";
import { useT } from "@/lib/i18n";
import type { Briefing } from "@/lib/types";
import { StepSection } from "./StepSection";

/** Category 5: the full briefing (or its loading / empty placeholder). */
export default function BriefingPanel({
  briefing, loading, sectionRef,
}: Readonly<{
  briefing: Briefing | null;
  loading: boolean;
  sectionRef: (el: HTMLElement | null) => void;
}>) {
  const { t } = useT();
  return (
    <StepSection id="briefing" index={5} label={t("nav_briefing")} padding="pt-10 pb-16" sectionRef={sectionRef}>
      {briefing ? (
        <BriefingView briefing={briefing} />
      ) : (
        <div className="flex h-64 items-center justify-center rounded-2xl border border-[var(--line)] bg-[var(--panel)] text-[var(--muted)]">
          {loading ? t("generating_briefing") : t("no_briefing_yet")}
        </div>
      )}
    </StepSection>
  );
}
