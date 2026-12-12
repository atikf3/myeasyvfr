"use client";

import { useT } from "@/lib/i18n";
import type { Flag } from "@/lib/types";

export const FLAG_META: Record<
  Flag,
  { label: string; bg: string; text: string; ring: string; dot: string }
> = {
  OK: {
    label: "GO",
    bg: "bg-[var(--ok)]/15",
    text: "text-[var(--ok)]",
    ring: "ring-[var(--ok)]/40",
    dot: "bg-[var(--ok)]",
  },
  INCOMPLETE: {
    label: "INCOMPLETE",
    bg: "bg-[var(--incomplete)]/15",
    text: "text-[var(--incomplete)]",
    ring: "ring-[var(--incomplete)]/40",
    dot: "bg-[var(--incomplete)]",
  },
  CAUTION: {
    label: "CAUTION",
    bg: "bg-[var(--caution)]/15",
    text: "text-[var(--caution)]",
    ring: "ring-[var(--caution)]/40",
    dot: "bg-[var(--caution)]",
  },
  NOGO: {
    label: "NO-GO",
    bg: "bg-[var(--nogo)]/15",
    text: "text-[var(--nogo)]",
    ring: "ring-[var(--nogo)]/40",
    dot: "bg-[var(--nogo)]",
  },
  INFO: {
    label: "INFO",
    bg: "bg-[var(--info)]/15",
    text: "text-[var(--info)]",
    ring: "ring-[var(--info)]/40",
    dot: "bg-[var(--info)]",
  },
};

/** Metadata for a flag; unknown strings (newer backend) get the most severe styling. */
export function flagMeta(flag: string): (typeof FLAG_META)[Flag] {
  const m = (FLAG_META as Record<string, (typeof FLAG_META)[Flag] | undefined>)[flag];
  if (m) return m;
  console.warn(`Unknown flag "${flag}" — rendering as NO-GO`);
  return FLAG_META.NOGO;
}

export function FlagPill({ flag }: Readonly<{ flag: Flag }>) {
  const m = flagMeta(flag);
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide ring-1 ${m.bg} ${m.text} ${m.ring}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${m.dot}`} />
      {m.label}
    </span>
  );
}

export function VerdictBadge({
  flag,
  stale = false,
  demo = false,
}: Readonly<{ flag: Flag; stale?: boolean; demo?: boolean }>) {
  const { t } = useT();
  const m = flagMeta(flag);
  // Spec 9: unverified (demo) profile is never a "usable for flight" verdict.
  const demoNotVerdict = demo && (flag === "OK" || flag === "INFO" || flag === "INCOMPLETE");
  if (stale) {
    return (
      <div
        data-testid="verdict-badge"
        data-stale="true"
        className="flex flex-col items-center justify-center rounded-2xl bg-[var(--panel-2)] px-6 py-4 opacity-70 ring-2 ring-[var(--line)]"
      >
        <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-[var(--muted)]">
          Overall
        </span>
        <span className="text-center text-lg font-black tracking-tight text-[var(--muted)]">
          {t("verdict_stale")}
        </span>
      </div>
    );
  }
  return (
    <div
      data-testid="verdict-badge"
      data-demo={demoNotVerdict ? "true" : undefined}
      className={`flex flex-col items-center justify-center rounded-2xl px-6 py-4 ring-2 ${m.bg} ${m.ring}`}
    >
      <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-[var(--muted)]">
        Overall
      </span>
      <span
        className={`text-center font-black tracking-tight ${m.text} ${demoNotVerdict ? "text-xl" : "text-3xl"}`}
      >
        {demoNotVerdict ? t("verdict_demo") : m.label}
      </span>
    </div>
  );
}
