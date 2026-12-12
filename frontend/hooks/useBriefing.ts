"use client";

import { useCallback, useRef, useState } from "react";
import { postBriefing } from "@/lib/api";
import type { Briefing, FlightRequest } from "@/lib/types";

/**
 * Fetches the briefing and tracks loading / refresh-live / error state.
 *
 * `briefedFlight` is the exact flight the shown `briefing` was produced from
 * (exports and save-route must use it, not the live edited form). The briefing
 * is *stale* — see `isStale` — whenever a request is in flight, the last
 * request failed, or the form no longer matches `briefedFlight`.
 */
export function useBriefing() {
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const [briefedFlight, setBriefedFlight] = useState<FlightRequest | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  const generate = useCallback(async (f: FlightRequest, refresh = false) => {
    const id = ++latest.current;
    const snapshot = structuredClone(f);
    setLoading(true);
    setRefreshing(refresh);
    setError(null);
    try {
      const b = await postBriefing(snapshot, refresh);
      if (id !== latest.current) return; // superseded by a newer request
      setBriefing(b);
      setBriefedFlight(snapshot);
    } catch (e) {
      if (id !== latest.current) return;
      setError(e instanceof Error ? e.message : "Failed to generate briefing");
    } finally {
      if (id === latest.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  /** True when the shown verdict must not be relied on for the given form state. */
  const isStale = useCallback(
    (current: FlightRequest): boolean =>
      loading ||
      error !== null ||
      briefing === null ||
      briefedFlight === null ||
      JSON.stringify(current) !== JSON.stringify(briefedFlight),
    [loading, error, briefing, briefedFlight],
  );

  return { briefing, briefedFlight, loading, refreshing, error, generate, isStale };
}
