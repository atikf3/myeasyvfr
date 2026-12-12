"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  getAircraftProfileDetail,
  getAircraftProfilesAuthed,
  getMinimaProfiles,
} from "@/lib/api";
import { defaultFlight } from "@/lib/defaults";
import {
  clearNotam,
  isFresh,
  loadNotam,
  routeKey,
  saveNotam,
  type NotamCtx,
} from "@/lib/notam";
import type {
  AircraftProfileDetail,
  AircraftProfileSummary,
  FlightRequest,
  MinimaProfileSummary,
} from "@/lib/types";

interface Options {
  /** Fetches a briefing for a flight (from useBriefing). */
  generate: (f: FlightRequest, refresh?: boolean) => Promise<void>;
  /** Called once after the first briefing has been requested on mount. */
  refreshSavedRoutes: () => Promise<void>;
}

/**
 * Workspace state: the flight form (with aircraft / fuel / minima overrides),
 * profile lists, the selected aircraft's detail, and the manual NOTAM
 * confirmation (valid 6 h, for the route it was made for).
 */
export function useFlightWorkspace({ generate, refreshSavedRoutes }: Options) {
  const [flight, setFlight] = useState<FlightRequest>(defaultFlight);
  const [aircraft, setAircraft] = useState<AircraftProfileSummary[]>([]);
  const [minima, setMinima] = useState<MinimaProfileSummary[]>([]);
  const [detail, setDetail] = useState<AircraftProfileDetail | null>(null);
  const [notamExpired, setNotamExpired] = useState(false);

  const patch = useCallback(
    (p: Partial<FlightRequest>) => setFlight((prev) => ({ ...prev, ...p })),
    [],
  );

  const flightRef = useRef(flight);
  flightRef.current = flight;

  const setNotamConfirmed = useCallback(
    (on: boolean) => {
      const cur = flightRef.current;
      const at = on ? new Date().toISOString() : null;
      if (at) saveNotam(at, routeKey(cur.route));
      else clearNotam();
      setNotamExpired(false);
      const next = { ...cur, notam_confirmed_at: at };
      flightRef.current = next;
      setFlight(next);
      void generate(next);
    },
    [generate],
  );

  // Drop a confirmation that has aged out (> 6 h) and refresh the verdict.
  useEffect(() => {
    const id = setInterval(() => {
      const cur = flightRef.current;
      if (cur.notam_confirmed_at && !isFresh(cur.notam_confirmed_at)) {
        clearNotam();
        setNotamExpired(true);
        const next = { ...cur, notam_confirmed_at: null };
        flightRef.current = next;
        setFlight(next);
        void generate(next);
      }
    }, 30_000);
    return () => clearInterval(id);
  }, [generate]);

  // The NOTAMs checked were for another route: changing dep/dest/alt clears the confirmation.
  const currentRouteKey = routeKey(flight.route);
  useEffect(() => {
    const cur = flightRef.current;
    if (cur.notam_confirmed_at) {
      clearNotam();
      setNotamExpired(false);
      setFlight((prev) => ({ ...prev, notam_confirmed_at: null }));
    }
  }, [currentRouteKey]);

  const notamCtx: NotamCtx = useMemo(
    () => ({
      confirmedAt: flight.notam_confirmed_at ?? null,
      expired: notamExpired,
      setConfirmed: setNotamConfirmed,
    }),
    [flight.notam_confirmed_at, notamExpired, setNotamConfirmed],
  );

  const loadDetail = useCallback(async (id: string) => {
    try {
      setDetail(await getAircraftProfileDetail(id));
    } catch { setDetail(null); }
  }, []);

  const onSelectProfile = useCallback(
    (id: string) => {
      patch({ aircraft_profile_id: id, aircraft_override: null });
      loadDetail(id);
    },
    [patch, loadDetail],
  );

  /** Swap in a whole flight (reset / saved route): drops any NOTAM confirmation. */
  const replaceFlight = useCallback(
    (f: FlightRequest): Promise<void> => {
      clearNotam();
      setNotamExpired(false);
      setFlight(f);
      return loadDetail(f.aircraft_profile_id);
    },
    [loadDetail],
  );

  const resetDefaults = useCallback(() => {
    void replaceFlight(defaultFlight());
  }, [replaceFlight]);

  // initial load: restore a fresh NOTAM confirmation, fetch profiles, first briefing
  useEffect(() => {
    void (async () => {
      const init = defaultFlight();
      const stored = loadNotam();
      if (stored) {
        if (isFresh(stored.at) && stored.route === routeKey(init.route)) {
          init.notam_confirmed_at = stored.at;
          flightRef.current = { ...flightRef.current, notam_confirmed_at: stored.at };
          setFlight((prev) => ({ ...prev, notam_confirmed_at: stored.at }));
        } else {
          clearNotam();
          if (!isFresh(stored.at)) setNotamExpired(true);
        }
      }
      try {
        const [ac, mn] = await Promise.all([getAircraftProfilesAuthed(), getMinimaProfiles()]);
        setAircraft(ac);
        setMinima(mn);
      } catch { /* profiles best-effort */ }
      await loadDetail(init.aircraft_profile_id);
      await generate(init);
      await refreshSavedRoutes();
    })();
  }, [generate, loadDetail, refreshSavedRoutes]);

  return {
    flight, patch, aircraft, minima, detail, notamCtx,
    onSelectProfile, replaceFlight, resetDefaults,
  };
}
