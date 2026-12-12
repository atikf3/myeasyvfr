"use client";

import type {
  AircraftProfileDetail,
  AircraftProfileSummary,
  Briefing,
  FlightRequest,
  MinimaProfileSummary,
} from "@/lib/types";
import type { StepId } from "@/lib/steps";
import type { WeightUnit } from "@/lib/units";
import AircraftPanel from "./AircraftPanel";
import BriefingPanel from "./BriefingPanel";
import FlightPanel from "./FlightPanel";
import LoadFuelPanel from "./LoadFuelPanel";
import MinimaPanel from "./MinimaPanel";
import { StepDivider } from "./StepSection";

interface Props {
  flight: FlightRequest;
  patch: (p: Partial<FlightRequest>) => void;
  aircraft: AircraftProfileSummary[];
  minima: MinimaProfileSummary[];
  detail: AircraftProfileDetail | null;
  unit: WeightUnit;
  briefing: Briefing | null;
  loading: boolean;
  onSelectProfile: (id: string) => void;
  registerSection: (id: StepId) => (el: HTMLElement | null) => void;
}

/** The five category panels in protocol order, separated by dividers. */
export default function StepPanels({
  flight, patch, aircraft, minima, detail, unit, briefing, loading,
  onSelectProfile, registerSection,
}: Readonly<Props>) {
  return (
    <>
      <FlightPanel
        flight={flight} patch={patch} aircraft={aircraft} briefing={briefing}
        onSelectProfile={onSelectProfile} sectionRef={registerSection("flight")}
      />
      <StepDivider />
      <AircraftPanel
        flight={flight} patch={patch} profiles={aircraft} detail={detail} unit={unit}
        briefing={briefing} onSelectProfile={onSelectProfile} sectionRef={registerSection("aircraft")}
      />
      <StepDivider />
      <LoadFuelPanel
        flight={flight} patch={patch} detail={detail} unit={unit}
        briefing={briefing} sectionRef={registerSection("load")}
      />
      <StepDivider />
      <MinimaPanel
        flight={flight} patch={patch} profiles={minima}
        briefing={briefing} sectionRef={registerSection("minima")}
      />
      <StepDivider />
      <BriefingPanel briefing={briefing} loading={loading} sectionRef={registerSection("briefing")} />
    </>
  );
}
