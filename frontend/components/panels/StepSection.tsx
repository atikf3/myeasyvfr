"use client";

import type { ReactNode } from "react";
import { SectionResults } from "@/components/BriefingView";
import { useT } from "@/lib/i18n";
import type { StepId } from "@/lib/steps";
import type { Briefing } from "@/lib/types";

/** Shared shell of a category panel: anchor section, numbered header, children. */
export function StepSection({
  id, index, label, padding, sectionRef, children,
}: Readonly<{
  id: StepId;
  index: number;
  label: string;
  /** vertical padding classes (first/last panels differ) */
  padding: string;
  sectionRef: (el: HTMLElement | null) => void;
  children: ReactNode;
}>) {
  return (
    <section
      data-step={id}
      ref={sectionRef}
      className={`scroll-mt-[140px] lg:scroll-mt-6 ${padding}`}
    >
      <StepHeader index={index} label={label} />
      {children}
    </section>
  );
}

function StepHeader({ index, label }: Readonly<{ index: number; label: string }>) {
  return (
    <div className="mb-5 flex items-center gap-3">
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[var(--accent)]/15 text-[12px] font-bold text-[var(--accent)]">
        {index}
      </span>
      <h2 className="text-[15px] font-bold tracking-tight text-[var(--ink)]">{label}</h2>
    </div>
  );
}

export function StepDivider() {
  return <div className="h-px bg-[var(--line)]/50 my-1" />;
}

/** The briefing sections relevant to a panel, shown under its editor once a briefing exists. */
export function InlineResults({ briefing, titles }: Readonly<{ briefing: Briefing; titles: string[] }>) {
  const { t } = useT();
  return (
    <div className="mt-6 space-y-2">
      <h3 className="text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
        {t("result_last_generated")}
      </h3>
      <SectionResults briefing={briefing} titles={titles} />
    </div>
  );
}
