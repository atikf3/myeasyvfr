"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { StepId } from "@/lib/steps";

/** Tracks which category section is in view (for the sidebar highlight) and scrolls to one. */
export function useActiveStep() {
  const [active, setActive] = useState<StepId>("flight");
  const sectionRefs = useRef<Record<StepId, HTMLElement | null>>({
    flight: null, aircraft: null, load: null, minima: null, briefing: null,
  });

  const registerSection = useCallback(
    (id: StepId) => (el: HTMLElement | null) => { sectionRefs.current[id] = el; },
    [],
  );

  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const id = (entry.target as HTMLElement).dataset.step as StepId;
            if (id) setActive(id);
          }
        }
      },
      { rootMargin: "-40% 0px -55% 0px", threshold: 0 },
    );
    for (const el of Object.values(sectionRefs.current)) {
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, []);

  const scrollTo = useCallback((id: string) => {
    sectionRefs.current[id as StepId]?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  return { active, registerSection, scrollTo };
}
