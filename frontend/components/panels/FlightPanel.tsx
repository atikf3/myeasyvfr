"use client";

import FlightEditor from "@/components/editors/FlightEditor";
import { useT } from "@/lib/i18n";
import type { AircraftProfileSummary, Briefing, FlightRequest } from "@/lib/types";
import { InlineResults, StepSection } from "./StepSection";

/** Category 1: flight & route. */
export default function FlightPanel({
  flight, patch, aircraft, briefing, onSelectProfile, sectionRef,
}: Readonly<{
  flight: FlightRequest;
  patch: (p: Partial<FlightRequest>) => void;
  aircraft: AircraftProfileSummary[];
  briefing: Briefing | null;
  onSelectProfile: (id: string) => void;
  sectionRef: (el: HTMLElement | null) => void;
}>) {
  const { t } = useT();
  return (
    <StepSection id="flight" index={1} label={t("nav_flight")} padding="pb-10" sectionRef={sectionRef}>
      <FlightEditor flight={flight} patch={patch} aircraft={aircraft} onSelectProfile={onSelectProfile} />
      {briefing && <InlineResults briefing={briefing} titles={["Timetable", "Navigation log", "Route briefing"]} />}
    </StepSection>
  );
}
