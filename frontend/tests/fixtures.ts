import type { Briefing, BriefingSection } from "@/lib/types";

export function section(over: Partial<BriefingSection> = {}): BriefingSection {
  return {
    title: "Weather",
    flag: "OK",
    items: [],
    resources: [],
    available: true,
    ...over,
  };
}

export function briefing(over: Partial<Briefing> = {}): Briefing {
  return {
    flight: {},
    aircraft_label: "HB-OJI",
    sections: [section()],
    overall: "OK",
    generated_at: "2026-11-27T10:00:00Z",
    disclaimer: "Decision support only.",
    demo_data: false,
    ...over,
  };
}
