import type { NavItem } from "@/components/Sidebar";
import type { Briefing, Flag } from "@/lib/types";

/** The five workspace categories, in order, with the briefing sections each one summarises. */
export const STEP_DEFS = [
  { id: "flight",   labelKey: "nav_flight",   hintKey: "nav_flight_hint",   sections: ["Timetable", "Navigation log", "Route briefing"] },
  { id: "aircraft", labelKey: "nav_aircraft",  hintKey: "nav_aircraft_hint", sections: ["Weight & Balance"] },
  { id: "load",     labelKey: "nav_load",      hintKey: "nav_load_hint",     sections: ["Weight & Balance", "Fuel"] },
  { id: "minima",   labelKey: "nav_minima",    hintKey: "nav_minima_hint",   sections: ["Weather"] },
  { id: "briefing", labelKey: "nav_briefing",  hintKey: "nav_briefing_hint", sections: [] },
] as const;

export type StepId = (typeof STEP_DEFS)[number]["id"];

const SEVERITY: Record<Flag, number> = { INFO: 0, OK: 1, INCOMPLETE: 2, CAUTION: 3, NOGO: 4 };

function worstFlag(flags: Flag[]): Flag | undefined {
  if (!flags.length) return undefined;
  return flags.reduce((a, b) => (SEVERITY[b] > SEVERITY[a] ? b : a), flags[0]);
}

/** Sidebar items with a status dot derived from the briefing's section flags. */
export function buildNavItems(
  briefing: Briefing | null,
  t: (key: string) => string,
): NavItem[] {
  const catFlag = (titles: readonly string[]): Flag | undefined =>
    briefing
      ? worstFlag(
          briefing.sections
            .filter((s) => titles.some((tt) => s.title.startsWith(tt)))
            .map((s) => s.flag),
        )
      : undefined;
  return STEP_DEFS.map((step) => ({
    id: step.id,
    label: t(step.labelKey),
    hint: t(step.hintKey),
    flag: step.id === "briefing" ? briefing?.overall : catFlag(step.sections),
  }));
}
