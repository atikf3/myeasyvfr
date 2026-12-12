"use client";

import LoadFuelEditor from "@/components/editors/LoadFuelEditor";
import { useT } from "@/lib/i18n";
import type { AircraftProfileDetail, Briefing, FlightRequest } from "@/lib/types";
import type { WeightUnit } from "@/lib/units";
import { InlineResults, StepSection } from "./StepSection";

/** Category 3: load stations and fuel plan. */
export default function LoadFuelPanel({
  flight, patch, detail, unit, briefing, sectionRef,
}: Readonly<{
  flight: FlightRequest;
  patch: (p: Partial<FlightRequest>) => void;
  detail: AircraftProfileDetail | null;
  unit: WeightUnit;
  briefing: Briefing | null;
  sectionRef: (el: HTMLElement | null) => void;
}>) {
  const { t } = useT();
  const stations = (flight.aircraft_override ?? detail?.aircraft)?.stations ?? [];
  return (
    <StepSection id="load" index={3} label={t("nav_load")} padding="py-10" sectionRef={sectionRef}>
      <LoadFuelEditor flight={flight} patch={patch} stations={stations} unit={unit} />
      {briefing && <InlineResults briefing={briefing} titles={["Weight & Balance", "Fuel"]} />}
    </StepSection>
  );
}
