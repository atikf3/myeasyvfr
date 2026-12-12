"use client";

import MinimaEditor from "@/components/editors/MinimaEditor";
import { useT } from "@/lib/i18n";
import type { Briefing, FlightRequest, MinimaProfileSummary } from "@/lib/types";
import { InlineResults, StepSection } from "./StepSection";

/** Category 4: weather & minima. */
export default function MinimaPanel({
  flight, patch, profiles, briefing, sectionRef,
}: Readonly<{
  flight: FlightRequest;
  patch: (p: Partial<FlightRequest>) => void;
  profiles: MinimaProfileSummary[];
  briefing: Briefing | null;
  sectionRef: (el: HTMLElement | null) => void;
}>) {
  const { t } = useT();
  return (
    <StepSection id="minima" index={4} label={t("nav_minima")} padding="py-10" sectionRef={sectionRef}>
      <MinimaEditor flight={flight} patch={patch} profiles={profiles} />
      {briefing && <InlineResults briefing={briefing} titles={["Weather"]} />}
    </StepSection>
  );
}
