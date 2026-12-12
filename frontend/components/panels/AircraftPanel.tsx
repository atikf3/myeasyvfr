"use client";

import AircraftEditor from "@/components/editors/AircraftEditor";
import { useT } from "@/lib/i18n";
import type {
  AircraftProfileDetail,
  AircraftProfileSummary,
  Briefing,
  FlightRequest,
} from "@/lib/types";
import type { WeightUnit } from "@/lib/units";
import { InlineResults, StepSection } from "./StepSection";

/** Category 2: aircraft profile and overrides. */
export default function AircraftPanel({
  flight, patch, profiles, detail, unit, briefing, onSelectProfile, sectionRef,
}: Readonly<{
  flight: FlightRequest;
  patch: (p: Partial<FlightRequest>) => void;
  profiles: AircraftProfileSummary[];
  detail: AircraftProfileDetail | null;
  unit: WeightUnit;
  briefing: Briefing | null;
  onSelectProfile: (id: string) => void;
  sectionRef: (el: HTMLElement | null) => void;
}>) {
  const { t } = useT();
  return (
    <StepSection id="aircraft" index={2} label={t("nav_aircraft")} padding="py-10" sectionRef={sectionRef}>
      <AircraftEditor flight={flight} patch={patch} profiles={profiles} detail={detail} unit={unit} onSelectProfile={onSelectProfile} />
      {briefing && <InlineResults briefing={briefing} titles={["Weight & Balance"]} />}
    </StepSection>
  );
}
